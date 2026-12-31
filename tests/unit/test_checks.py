from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from invoiceflow.checks import check_invoice, iban_is_valid, italian_vat_is_valid
from invoiceflow.checks.evaluate import evaluate, main
from invoiceflow.importers.xml_parser import parse_invoices
from invoiceflow.model import Adjustment, Invoice, PensionContribution
from tools.generator import DatasetConfig, generate_dataset, write_dataset

SAMPLE = Path(__file__).parent.parent / "fixtures" / "IT01234567897_00001.xml"


def sample() -> Invoice:
    [invoice] = parse_invoices(SAMPLE.read_bytes())
    return invoice


def codes(invoice: Invoice) -> list[str]:
    return [finding.code for finding in check_invoice(invoice)]


def test_the_sample_invoice_passes_every_check() -> None:
    assert check_invoice(sample()) == []


def test_line_total() -> None:
    invoice = sample()
    line = replace(invoice.lines[0], total_price=Decimal("90.02"))
    findings = check_invoice(replace(invoice, lines=[line, invoice.lines[1]]))
    # the line no longer matches its quantity, and the 22% total no longer matches the lines
    assert [f.code for f in findings] == ["line_total", "taxable_amount"]
    finding = findings[0]
    assert finding.field == "DettaglioLinee[1]/PrezzoTotale"
    assert "20.00 x 4.50" in finding.message


def test_line_total_allows_one_cent() -> None:
    invoice = sample()
    line = replace(invoice.lines[0], total_price=Decimal("90.01"))
    assert "line_total" not in codes(replace(invoice, lines=[line, invoice.lines[1]]))


def test_missing_quantity_counts_as_one() -> None:
    invoice = sample()
    line = replace(invoice.lines[1], quantity=None)  # 18.00 x 1
    assert codes(replace(invoice, lines=[invoice.lines[0], line])) == []


def test_taxable_amount() -> None:
    invoice = sample()
    summary = replace(invoice.vat_summary[0], taxable_cents=9100)
    summaries = [summary, invoice.vat_summary[1]]
    assert "taxable_amount" in codes(replace(invoice, vat_summary=summaries))


def test_lines_without_their_vat_summary() -> None:
    invoice = sample()
    [finding] = [
        f
        for f in check_invoice(replace(invoice, vat_summary=invoice.vat_summary[:1]))
        if f.code == "taxable_amount"
    ]
    assert "no DatiRiepilogo" in finding.message


def test_taxable_amount_rounds_only_the_sum() -> None:
    # three lines of 0.333333 add up to 0.999999, which rounds to 1.00: correct
    invoice = sample()
    third = replace(
        invoice.lines[0],
        quantity=Decimal(1),
        unit_price=Decimal("0.333333"),
        total_price=Decimal("0.333333"),
    )
    summary = replace(invoice.vat_summary[0], taxable_cents=100, vat_cents=22)
    changed = replace(invoice, lines=[third, third, third], vat_summary=[summary])
    assert "taxable_amount" not in codes(changed)


def test_vat_amount() -> None:
    invoice = sample()
    summary = replace(invoice.vat_summary[0], vat_cents=1990)
    assert "vat_amount" in codes(replace(invoice, vat_summary=[summary, invoice.vat_summary[1]]))


def test_document_total_and_payments() -> None:
    invoice = sample()
    assert codes(replace(invoice, total_cents=12900)) == [
        "document_total",
        "payment_amount",
    ]
    # the total is optional: without it, there is nothing to compare
    assert codes(replace(invoice, total_cents=None)) == []


def test_taxable_amount_allows_one_cent_of_rounding() -> None:
    invoice = sample()
    line = replace(invoice.lines[0], total_price=Decimal("90.01"))
    assert codes(replace(invoice, lines=[line, invoice.lines[1]])) == []


def test_taxable_amount_two_cents_off_is_reported() -> None:
    invoice = sample()
    line = replace(invoice.lines[0], total_price=Decimal("90.02"))
    assert "taxable_amount" in codes(replace(invoice, lines=[line, invoice.lines[1]]))


def test_payment_net_of_withholding_tax_is_correct() -> None:
    invoice = replace(sample(), withholding_cents=2160)
    net = [replace(payment, amount_cents=5346) for payment in invoice.payments]
    assert codes(replace(invoice, payments=net)) == []
    assert codes(invoice) == []  # the full total is accepted too


def test_payment_matching_neither_total_nor_net_is_reported() -> None:
    invoice = replace(sample(), withholding_cents=2160)
    wrong = [replace(payment, amount_cents=5000) for payment in invoice.payments]
    [finding] = check_invoice(replace(invoice, payments=wrong))
    assert finding.code == "payment_amount" and "106.92 after withholding" in finding.message


def test_payment_amount() -> None:
    invoice = sample()
    payment = replace(invoice.payments[0], amount_cents=6400)
    assert codes(replace(invoice, payments=[payment, invoice.payments[1]])) == ["payment_amount"]


def test_due_date_before_issue() -> None:
    invoice = sample()
    payment = replace(invoice.payments[0], due_date=date(2026, 10, 14))
    changed = replace(invoice, payments=[payment, invoice.payments[1]])
    assert codes(changed) == ["due_date_before_issue"]


@pytest.mark.parametrize(
    ("vat", "valid"),
    [
        ("01234567897", True),
        ("01234567890", False),  # the number in the official FatturaPA examples
        ("0123456789", False),
        ("0123456789A", False),
        ("０１２３４５６７８９７", False),  # full-width digits are not ASCII digits
    ],
)
def test_italian_vat(vat: str, valid: bool) -> None:
    assert italian_vat_is_valid(vat) is valid


def test_supplier_and_customer_vat_numbers() -> None:
    invoice = sample()
    supplier = replace(invoice.supplier, vat_number="01234567890")
    assert codes(replace(invoice, supplier=supplier)) == ["supplier_vat_number"]
    customer = replace(invoice.customer, country_code="IT", vat_number="12345678900")
    assert codes(replace(invoice, customer=customer)) == ["customer_vat_number"]
    foreign = replace(invoice.supplier, country_code="DE", vat_number="123456789")
    assert codes(replace(invoice, supplier=foreign)) == []  # other countries, other rules


@pytest.mark.parametrize(
    ("iban", "valid"),
    [
        ("IT60X0542811101000000123456", True),
        ("IT60 X054 2811 1010 0000 0123 456", True),  # spaces are allowed when written
        ("it60x0542811101000000123456", True),
        ("IT61X0542811101000000123456", False),  # wrong check digits
        ("IT60X0542811101000000123457", False),  # one digit changed
        ("IT60X054281110100000012345", False),  # too short for Italy
        ("DE89370400440532013000", True),
        ("", False),
    ],
)
def test_iban(iban: str, valid: bool) -> None:
    assert iban_is_valid(iban) is valid


def test_iban_rule() -> None:
    invoice = sample()
    payment = replace(invoice.payments[1], iban="IT60X0542811101000000123457")
    [finding] = check_invoice(replace(invoice, payments=[invoice.payments[0], payment]))
    assert (finding.code, finding.field) == ("iban", "DettaglioPagamento[2]/IBAN")
    no_iban = replace(invoice.payments[1], iban="")  # e.g. paid in cash: nothing to check
    assert codes(replace(invoice, payments=[invoice.payments[0], no_iban])) == []


def test_evaluation_on_a_generated_dataset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_dataset(generate_dataset(DatasetConfig(n_invoices=300, seed=5)), tmp_path)
    result = evaluate(tmp_path)
    assert sum(result.planted.values()) > 0
    assert result.caught == result.planted  # every planted error is caught
    assert result.false_alarms == []
    assert main([str(tmp_path)]) == 0
    assert "false alarms: 0" in capsys.readouterr().out


# ---- discounts, pension contributions, stamp duty, rounding ---------------------------------


def percent(value: str, kind: str = "SC") -> Adjustment:
    return Adjustment(kind=kind, percentage=Decimal(value))


@pytest.mark.parametrize(
    ("adjustments", "total"),
    [
        ((percent("10.00"),), "81.00"),
        ((percent("10.00"), percent("5.00")), "76.95"),  # one after the other, not 15%
        ((percent("10.00", "MG"),), "99.00"),
        ((Adjustment(kind="SC", amount=Decimal("0.50")),), "80.00"),  # taken off each unit
        # when both are written the amount wins
        ((Adjustment(kind="SC", percentage=Decimal(99), amount=Decimal("0.50")),), "80.00"),
    ],
)
def test_line_discounts(adjustments: tuple[Adjustment, ...], total: str) -> None:
    invoice = sample()  # line 1: 20 x 4.50
    line = replace(invoice.lines[0], adjustments=adjustments, total_price=Decimal(total))
    assert "line_total" not in codes(replace(invoice, lines=[line, invoice.lines[1]]))
    wrong = replace(line, total_price=Decimal(total) + Decimal("0.02"))
    assert "line_total" in codes(replace(invoice, lines=[wrong, invoice.lines[1]]))


def test_a_discount_that_was_not_applied_is_reported() -> None:
    invoice = sample()
    line = replace(invoice.lines[0], adjustments=(percent("10.00"),))  # still 90.00
    [finding] = check_invoice(replace(invoice, lines=[line, invoice.lines[1]]))
    assert finding.code == "line_total" and "4.50 before discounts" in finding.message


def with_pension() -> Invoice:
    """The sample with a 4% contribution on the 22% lines: 90.00 + 3.60, VAT 20.59."""
    invoice = sample()
    contribution = PensionContribution(
        kind="TC01", rate=Decimal("4.00"), amount_cents=360, vat_rate=Decimal("22.00")
    )
    summary = replace(invoice.vat_summary[0], taxable_cents=9360, vat_cents=2059)
    total = 9360 + 2059 + 1800 + 72
    return replace(
        invoice,
        pension_contributions=(contribution,),
        vat_summary=[summary, invoice.vat_summary[1]],
        total_cents=total,
        payments=[replace(invoice.payments[0], amount_cents=total)],
    )


def test_a_pension_contribution_is_part_of_the_taxable_amount() -> None:
    assert codes(with_pension()) == []
    findings = check_invoice(replace(with_pension(), pension_contributions=()))
    assert [f.code for f in findings] == ["taxable_amount"]


def test_a_pension_contribution_needs_its_vat_summary() -> None:
    invoice = with_pension()
    [contribution] = invoice.pension_contributions
    exempt = replace(contribution, vat_rate=Decimal("0.00"), exemption_code="N4")
    findings = check_invoice(replace(invoice, pension_contributions=(exempt,)))
    assert any("at 0.00% N4 but no DatiRiepilogo" in finding.message for finding in findings)


def test_summary_rounding_is_part_of_the_taxable_amount() -> None:
    invoice = sample()
    summary = replace(invoice.vat_summary[0], taxable_cents=8995, vat_cents=1979)
    summaries = [summary, invoice.vat_summary[1]]
    assert "taxable_amount" in codes(replace(invoice, vat_summary=summaries))
    summaries[0] = replace(summary, rounding=Decimal("-0.05"))
    assert "taxable_amount" not in codes(replace(invoice, vat_summary=summaries))


def total_and_payment(invoice: Invoice, total: int, paid: int) -> list[str]:
    payments = [replace(invoice.payments[0], amount_cents=paid)]
    return codes(replace(invoice, total_cents=total, payments=payments))


def test_stamp_duty_may_or_may_not_be_charged() -> None:
    invoice = replace(sample(), stamp_duty_cents=200)  # taxable + VAT = 128.52
    assert total_and_payment(invoice, 13052, 13052) == []
    assert total_and_payment(invoice, 12852, 12852) == []  # paid by the supplier
    assert total_and_payment(invoice, 13152, 13152) == ["document_total"]
    # an extra 2.00 is only fine on an invoice that declares the stamp duty
    assert total_and_payment(sample(), 13052, 13052) == ["document_total"]


def test_document_discount_and_rounding() -> None:
    discount = Adjustment(kind="SC", amount=Decimal("28.52"))
    discounted = replace(sample(), adjustments=(discount,))
    assert total_and_payment(discounted, 10000, 10000) == []
    assert total_and_payment(discounted, 12852, 12852) == []  # already in the line prices
    assert total_and_payment(discounted, 11000, 11000) == ["document_total"]

    rounded = replace(sample(), rounding_cents=-2)
    assert total_and_payment(rounded, 12850, 12850) == []
    assert total_and_payment(rounded, 12852, 12850) == []  # only the payment is rounded
    assert total_and_payment(rounded, 12852, 12800) == ["payment_amount"]


def test_the_message_lists_the_accepted_totals() -> None:
    invoice = replace(sample(), stamp_duty_cents=200, total_cents=20000, payments=[])
    [finding] = check_invoice(invoice)
    assert "add up to 128.52 (or 130.52 with" in finding.message
