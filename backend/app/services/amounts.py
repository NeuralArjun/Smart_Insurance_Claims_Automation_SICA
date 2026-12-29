"""Deterministic money arithmetic in Decimal."""
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate(*, labour: Decimal, parts: Decimal, tax: Decimal, claimed: Decimal,
              depreciation_rate: Decimal, deductible: Decimal, limit: Decimal,
              tax_rate: Decimal) -> dict:
    subtotal = money(labour + parts)
    line_total = money(subtotal + tax)
    expected_tax = money(subtotal * tax_rate)
    depreciation = money(parts * depreciation_rate)
    before_limit = max(Decimal("0.00"), money(claimed - depreciation - deductible))
    assessed = min(before_limit, money(limit))

    lines = [
        {"label": "Labour", "amount": str(money(labour))},
        {"label": "Parts", "amount": str(money(parts))},
        {"label": f"Tax on {subtotal:,.2f}", "amount": str(money(tax))},
        {"label": "Claimed amount", "amount": str(money(claimed)), "total": True},
        {"label": f"Less depreciation, {depreciation_rate * 100:.0f}% of parts", "amount": str(-depreciation)},
        {"label": "Less deductible", "amount": str(-money(deductible))},
    ]
    if before_limit > assessed:
        lines.append({"label": f"Capped at policy limit {limit:,.2f}", "amount": str(assessed - before_limit)})
    lines.append({"label": "Assessed amount", "amount": str(assessed), "total": True})

    problems = []
    if line_total != money(claimed):
        problems.append(f"Lines total {line_total:,.2f} but the claimed amount is {claimed:,.2f}")
    if abs(expected_tax - tax) > Decimal("1.00"):
        problems.append(f"Tax is {tax:,.2f}; {tax_rate * 100:.0f}% of the lines is {expected_tax:,.2f}")
    return {"assessed": assessed, "lines": lines, "problems": problems}


def needs_manager(amount: Decimal, threshold: Decimal, operator: str) -> bool:
    return amount >= threshold if operator == ">=" else amount > threshold
