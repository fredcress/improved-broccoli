"""Core data types. All money and quantities are Decimal - never float."""
from __future__ import annotations

import decimal
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

# Enough precision for tiny token amounts multiplied by large prices.
decimal.getcontext().prec = 50

ZERO = Decimal(0)
GBP = "GBP"

# Government currencies: not tracked as assets. Trades against them are valued in GBP
# (directly for GBP, via the export's GBP value otherwise). Stablecoins and tokenised
# currencies (USDC, TGBP, EURC...) are crypto and are NOT in this list.
FIAT = frozenset("""
GBP EUR USD CHF JPY AUD CAD NZD SEK NOK DKK PLN CZK HUF RON BGN ISK TRY ZAR SGD HKD
CNY INR KRW MXN BRL ARS CLP COP AED SAR ILS THB MYR IDR PHP VND NGN KES UAH
""".split())


class TxType(str, Enum):
    TRADE = "trade"          # swap one asset for another (incl. buy/sell vs GBP)
    TRANSFER = "transfer"    # between your own wallets - not a disposal
    INCOME = "income"        # staking, mining, airdrop-as-income, interest
    SPEND = "spend"          # paying for goods/services with crypto
    GIFT_OUT = "gift_out"    # gift to someone other than a spouse/civil partner
    GIFT_IN = "gift_in"      # gift received: acquired at market value, not income
    DEPOSIT = "deposit"      # funds arriving from outside (no tax effect by itself)
    WITHDRAWAL = "withdrawal"  # funds leaving (no tax effect by itself)


@dataclass
class Transaction:
    """One row of a normalised ledger, as read from an import."""
    timestamp: datetime        # timezone-aware
    type: TxType
    sent_amount: Decimal | None = None
    sent_asset: str | None = None
    received_amount: Decimal | None = None
    received_asset: str | None = None
    fee_amount: Decimal | None = None
    fee_asset: str | None = None
    value_gbp: Decimal | None = None      # market value of the transaction
    fee_value_gbp: Decimal | None = None  # market value of the fee
    label: str = ""
    description: str = ""
    txhash: str = ""
    wallet: str = ""
    source: str = ""                      # e.g. "file.csv:12" for error messages


class EventKind(str, Enum):
    ACQUISITION = "acquisition"
    DISPOSAL = "disposal"


@dataclass
class TaxEvent:
    """A CGT-relevant acquisition or disposal of a single asset, valued in GBP.

    For acquisitions `gbp` is the allowable cost (including fees).
    For disposals `gbp` is gross proceeds and `fees` the allowable disposal costs.
    """
    day: date                  # UK local date
    asset: str
    kind: EventKind
    qty: Decimal
    gbp: Decimal
    fees: Decimal = ZERO
    source: str = ""
    note: str = ""


@dataclass
class IncomeEvent:
    day: date
    asset: str
    qty: Decimal
    gbp: Decimal
    label: str = ""
    source: str = ""


@dataclass
class Match:
    rule: str          # "same-day", "bed-and-breakfast", "s104", "unmatched"
    qty: Decimal
    cost: Decimal
    proceeds: Decimal  # share of gross proceeds
    fees: Decimal      # share of disposal fees
    acquired_on: date | None = None

    @property
    def gain(self) -> Decimal:
        return self.proceeds - self.fees - self.cost


@dataclass
class Disposal:
    """All disposals of one asset on one UK day (treated as a single disposal)."""
    day: date
    asset: str
    qty: Decimal
    proceeds: Decimal
    fees: Decimal
    matches: list[Match] = field(default_factory=list)

    @property
    def cost(self) -> Decimal:
        return sum((m.cost for m in self.matches), ZERO)

    @property
    def gain(self) -> Decimal:
        return self.proceeds - self.fees - self.cost


@dataclass
class Pool:
    asset: str
    qty: Decimal = ZERO
    cost: Decimal = ZERO
