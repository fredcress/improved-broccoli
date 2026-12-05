"""UK tax-year helpers. A tax year runs 6 April to 5 April."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")

# Capital Gains Tax annual exempt amount, keyed by the tax year's start year.
ANNUAL_EXEMPT_AMOUNT = {
    2019: Decimal(12000),
    2020: Decimal(12300),
    2021: Decimal(12300),
    2022: Decimal(12300),
    2023: Decimal(6000),
    2024: Decimal(3000),
    2025: Decimal(3000),
    2026: Decimal(3000),
}

# CGT rates on cryptoassets changed part-way through 2024/25 (10%/20% -> 18%/24%),
# so SA108 asks for gains before and after this date separately.
RATE_CHANGE_2024 = date(2024, 10, 30)


def uk_date(ts: datetime) -> date:
    """The UK calendar date of a timezone-aware timestamp."""
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(LONDON).date()


def tax_year(d: date) -> int:
    """Start year of the tax year containing d (6 Apr 2024 - 5 Apr 2025 -> 2024)."""
    return d.year if (d.month, d.day) >= (4, 6) else d.year - 1


def label(start_year: int) -> str:
    return f"{start_year}/{(start_year + 1) % 100:02d}"


def bounds(start_year: int) -> tuple[date, date]:
    return date(start_year, 4, 6), date(start_year + 1, 4, 5)
