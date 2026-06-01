#!/usr/bin/env python3
"""
mortgage.py — Amortization schedule with variable interest rates and overpayments.

Usage example:
    python mortgage.py 400000 80000 1800 2026-06 3.5 \
        -ir 2027-01:4.1 -ir 2029-06:3.8 \
        -op 2026-03:5000 -op 2027-01:10000
"""

import argparse
import csv
import sys
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def parse_dated_value(raw: str, label: str) -> tuple[str, Decimal]:
    """Parse a 'YYYY-MM:value' string into (timestamp, Decimal)."""
    try:
        ts, val = raw.split(":", 1)
        year, month = ts.split("-")
        if len(year) != 4 or len(month) != 2:
            raise ValueError
        int(year); int(month)          # validate digits
        return ts, Decimal(val)
    except (ValueError, InvalidOperation):
        raise argparse.ArgumentTypeError(
            f"Invalid {label} format '{raw}': expected YYYY-MM:value (e.g. 2027-06:4.1)"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Output a mortgage amortization schedule as CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "property_cost",
        type=Decimal,
        metavar="PROPERTY_COST",
        help="Total value / purchase price of the property.",
    )
    parser.add_argument(
        "upfront_payment",
        type=Decimal,
        metavar="UPFRONT_PAYMENT",
        help="Amount paid upfront (deposit). Opening balance = property_cost - upfront_payment.",
    )
    parser.add_argument(
        "monthly_payment",
        type=Decimal,
        metavar="MONTHLY_PAYMENT",
        help="Fixed monthly payment amount.",
    )
    parser.add_argument(
        "start_date",
        metavar="START_DATE",
        help="First payment month as YYYY-MM (e.g. 2026-06).",
    )
    parser.add_argument(
        "interest_rate",
        type=Decimal,
        metavar="INTEREST_RATE",
        help="Initial annual interest rate as a percentage (e.g. 3.5 for 3.5%%).",
    )
    parser.add_argument(
        "-ir", "--interest-rate-change",
        dest="rate_changes",
        metavar="YYYY-MM:RATE",
        action="append",
        default=[],
        type=lambda s: parse_dated_value(s, "interest rate change"),
        help=(
            "Interest rate change at a given month, e.g. 2027-01:4.1. "
            "Repeatable. Used to model remortgaging events."
        ),
    )
    parser.add_argument(
        "-op", "--overpayment",
        dest="overpayments",
        metavar="YYYY-MM:AMOUNT",
        action="append",
        default=[],
        type=lambda s: parse_dated_value(s, "overpayment"),
        help=(
            "One-off principal overpayment at a given month, e.g. 2026-03:5000. "
            "Repeatable. Applied after the regular monthly payment for that month."
        ),
    )
    parser.add_argument(
        "--no-headers",
        action="store_true",
    )
    parser.add_argument(
        "--decimal-format",
        type=str,
        default="{value:,.0f}"
    )

    args = parser.parse_args()

    try:
        year, month = args.start_date.split("-")
        if len(year) != 4 or len(month) != 2:
            raise ValueError
        int(year); int(month)
    except ValueError:
        parser.error(f"Invalid START_DATE '{args.start_date}': expected YYYY-MM (e.g. 2026-06).")
    return args


# ---------------------------------------------------------------------------
# Core simulation
# ---------------------------------------------------------------------------

TWO = Decimal("0.01")
ONE = Decimal("0.1")
ZERO = Decimal("0")


def d2(v: Decimal) -> Decimal:
    """Round to 2 decimal places."""
    return v.quantize(TWO, rounding=ROUND_HALF_UP)


def months_remaining(balance: Decimal, monthly_payment: Decimal, monthly_rate: Decimal) -> Decimal:
    """
    Calculate months to pay off `balance` at `monthly_rate` with `monthly_payment`.
    Uses the standard amortization formula; falls back to simple division when rate=0.
    Returns Decimal months (may be fractional for the final partial month).
    """
    if balance <= ZERO:
        return ZERO
    if monthly_rate == ZERO:
        return balance / monthly_payment
    # n = -log(1 - r*B/P) / log(1+r)
    import math
    r = float(monthly_rate)
    B = float(balance)
    P = float(monthly_payment)
    arg = 1.0 - r * B / P
    if arg <= 0:
        # Payment doesn't cover interest — technically infinite, cap at something large
        return Decimal("9999")
    n = -math.log(arg) / math.log(1.0 + r)
    return Decimal(str(n))


def years_str(months: Decimal) -> str:
    years = (months / Decimal("12")).quantize(ONE, rounding=ROUND_HALF_UP)
    return str(years)


def next_month(yyyy_mm: str) -> str:
    year, month = int(yyyy_mm[:4]), int(yyyy_mm[5:7])
    month += 1
    if month > 12:
        month = 1
        year += 1
    return f"{year:04d}-{month:02d}"


def simulate(
    property_cost: Decimal,
    upfront_payment: Decimal,
    monthly_payment: Decimal,
    initial_rate: Decimal,
    start_date: str,
    rate_changes: list[tuple[str, Decimal]],
    overpayments: list[tuple[str, Decimal]],
) -> list[dict]:
    """Run the amortization simulation and return a list of row dicts."""

    # Build lookup maps
    rate_map: dict[str, Decimal] = {ts: rate for ts, rate in rate_changes}
    op_map: dict[str, Decimal] = {}
    for ts, amount in overpayments:
        op_map[ts] = op_map.get(ts, ZERO) + amount

    balance = d2(property_cost - upfront_payment)
    current_rate = initial_rate  # annual %
    cumulative_principal = ZERO   # excluding upfront
    cumulative_total_paid = upfront_payment
    current_ts = start_date

    rows = []

    while balance > ZERO:
        # Apply any rate change effective this month
        if current_ts in rate_map:
            current_rate = rate_map[current_ts]

        monthly_rate = current_rate / Decimal("100") / Decimal("12")

        # --- Regular monthly payment ---
        interest_this_month = d2(balance * monthly_rate)
        # Clamp payment so we don't overshoot
        actual_payment = min(monthly_payment, balance + interest_this_month)
        principal_this_month = d2(actual_payment - interest_this_month)

        balance = d2(balance - principal_this_month)
        cumulative_principal += principal_this_month
        cumulative_total_paid += actual_payment

        interest_ratio = (
            (interest_this_month / actual_payment)
            if actual_payment > ZERO else ZERO
        )

        months_left = months_remaining(balance, monthly_payment, monthly_rate)

        rows.append({
            "timestamp": current_ts,
            "payment_type": "monthly",
            "payment_amount": d2(actual_payment),
            "balance_remaining": d2(balance),
            "cumulative_paid_incl_upfront": d2(cumulative_total_paid),
            "cumulative_principal_excl_upfront": d2(cumulative_principal),
            "principal_paid": d2(principal_this_month),
            "interest_paid": d2(interest_this_month),
            "interest_pct": f"{interest_ratio * 100:.0f}%",
            "years_to_payoff": years_str(months_left),
        })

        # --- Overpayment this month (applied after regular payment) ---
        if current_ts in op_map and balance > ZERO:
            op_amount = min(op_map[current_ts], balance)
            balance = d2(balance - op_amount)
            cumulative_principal += op_amount
            cumulative_total_paid += op_amount

            months_left_after_op = months_remaining(balance, monthly_payment, monthly_rate)

            rows.append({
                "timestamp": current_ts,
                "payment_type": "overpayment",
                "payment_amount": d2(op_amount),
                "balance_remaining": d2(balance),
                "cumulative_paid_incl_upfront": d2(cumulative_total_paid),
                "cumulative_principal_excl_upfront": d2(cumulative_principal),
                "principal_paid": d2(op_amount),
                "interest_paid": "",
                "interest_pct": "",
                "years_to_payoff": years_str(months_left_after_op),
            })

        if balance <= ZERO:
            break

        current_ts = next_month(current_ts)

    return rows


# ---------------------------------------------------------------------------
# CSV output
# ---------------------------------------------------------------------------

HEADERS = [
    "timestamp",
    "payment_type",
    "payment_amount",
    "balance_remaining",
    "cumulative_paid_incl_upfront",
    "cumulative_principal_excl_upfront",
    "principal_paid",
    "interest_paid",
    "interest_pct",
    "years_to_payoff",
]


def write_csv(rows: list[dict], *, with_headers:bool, with_format:str) -> None:
    writer = csv.DictWriter(sys.stdout, fieldnames=HEADERS, lineterminator="\n", delimiter="\t")
    if with_headers:
        writer.writeheader()
    for row in rows:
        formatted_row:dict[str, str] = {
            key:str(format_value(value, with_format) if isinstance(value, Decimal) else value)
            for key, value in row.items()
        }
        writer.writerow(formatted_row)

def format_value(value: Decimal, template: str) -> str:
    class Formatter:
        def __format__(self, spec:str) -> str:
            # Apply the user's format spec first
            formatted = format(value, spec)

            # Replace Python's thousands separator with dots
            #if "," in formatted:
            #    formatted = formatted.replace(",", ".")

            return formatted

    return template.format(value=Formatter())


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    args = parse_args()

    if args.upfront_payment >= args.property_cost:
        print("Error: upfront_payment must be less than property_cost.", file=sys.stderr)
        sys.exit(1)
    if args.monthly_payment <= ZERO:
        print("Error: monthly_payment must be positive.", file=sys.stderr)
        sys.exit(1)
    if args.interest_rate < ZERO:
        print("Error: interest_rate must be non-negative.", file=sys.stderr)
        sys.exit(1)

    rows = simulate(
        property_cost=args.property_cost,
        upfront_payment=args.upfront_payment,
        monthly_payment=args.monthly_payment,
        initial_rate=args.interest_rate,
        start_date=args.start_date,
        rate_changes=args.rate_changes,
        overpayments=args.overpayments,
    )
    write_csv(rows, with_headers=not args.no_headers, with_format=args.decimal_format)


if __name__ == "__main__":
    main()
