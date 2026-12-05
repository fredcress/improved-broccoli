"""Turn ledger transactions into CGT events (acquisitions/disposals) and income.

Conventions
-----------
* `sent_amount` excludes the fee; the fee is a separate leg.
* A fee paid in crypto is itself a disposal of that crypto (proceeds = its GBP value).
* Trading fees are allowable: added to acquisition cost on a GBP purchase,
  otherwise deducted from the disposal proceeds.
* Fees on transfers between your own wallets are NOT allowable costs, but paying
  them in crypto is still a disposal of the fee tokens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from .models import GBP, ZERO, EventKind, IncomeEvent, TaxEvent, Transaction, TxType
from .uk.taxyear import uk_date


class NormalizeError(ValueError):
    pass


@dataclass
class Normalized:
    events: list[TaxEvent] = field(default_factory=list)
    income: list[IncomeEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _is_gbp(asset: str | None) -> bool:
    return asset is not None and asset.upper() == GBP


def _trade_value(tx: Transaction) -> Decimal:
    if _is_gbp(tx.sent_asset):
        return tx.sent_amount
    if _is_gbp(tx.received_asset):
        return tx.received_amount
    if tx.value_gbp is None:
        raise NormalizeError(f"{tx.source}: crypto-to-crypto trade needs value_gbp")
    return tx.value_gbp


def _fee_value(tx: Transaction, trade_value: Decimal | None) -> Decimal:
    if not tx.fee_amount:
        return ZERO
    if _is_gbp(tx.fee_asset):
        return tx.fee_amount
    if tx.fee_value_gbp is not None:
        return tx.fee_value_gbp
    # Derive from the trade's own exchange rate when the fee is in a traded asset.
    if trade_value is not None:
        if tx.fee_asset == tx.sent_asset and tx.sent_amount:
            return trade_value * tx.fee_amount / tx.sent_amount
        if tx.fee_asset == tx.received_asset and tx.received_amount:
            return trade_value * tx.fee_amount / tx.received_amount
    raise NormalizeError(f"{tx.source}: fee in {tx.fee_asset} needs fee_value_gbp")


def _fee_disposal(tx: Transaction, fee_gbp: Decimal) -> list[TaxEvent]:
    if not tx.fee_amount or _is_gbp(tx.fee_asset):
        return []
    return [TaxEvent(uk_date(tx.timestamp), tx.fee_asset, EventKind.DISPOSAL,
                     tx.fee_amount, fee_gbp, source=tx.source, note="fee")]


def normalize_tx(tx: Transaction, out: Normalized) -> None:
    day = uk_date(tx.timestamp)

    if tx.type is TxType.TRADE:
        if not (tx.sent_asset and tx.sent_amount and tx.received_asset and tx.received_amount):
            raise NormalizeError(f"{tx.source}: trade needs sent and received legs")
        value = _trade_value(tx)
        fee = _fee_value(tx, value)
        if _is_gbp(tx.sent_asset):  # buy with GBP: fee adds to cost
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, value + fee, source=tx.source))
        else:
            out.events.append(TaxEvent(day, tx.sent_asset, EventKind.DISPOSAL,
                                       tx.sent_amount, value, fees=fee, source=tx.source))
            if not _is_gbp(tx.received_asset):
                out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                           tx.received_amount, value, source=tx.source))
        out.events.extend(_fee_disposal(tx, fee))

    elif tx.type is TxType.INCOME:
        if not (tx.received_asset and tx.received_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: income needs received leg and value_gbp")
        out.income.append(IncomeEvent(day, tx.received_asset, tx.received_amount,
                                      tx.value_gbp, tx.label, tx.source))
        if not _is_gbp(tx.received_asset):
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, tx.value_gbp, source=tx.source,
                                       note=tx.label or "income"))
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))

    elif tx.type is TxType.GIFT_IN:
        if not (tx.received_asset and tx.received_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: gift_in needs received leg and value_gbp")
        if not _is_gbp(tx.received_asset):
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, tx.value_gbp, source=tx.source,
                                       note="gift received"))

    elif tx.type in (TxType.SPEND, TxType.GIFT_OUT):
        if not (tx.sent_asset and tx.sent_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: {tx.type.value} needs sent leg and value_gbp")
        fee = _fee_value(tx, tx.value_gbp)
        if not _is_gbp(tx.sent_asset):
            out.events.append(TaxEvent(day, tx.sent_asset, EventKind.DISPOSAL, tx.sent_amount,
                                       tx.value_gbp, fees=fee, source=tx.source,
                                       note=tx.type.value))
        out.events.extend(_fee_disposal(tx, fee))

    elif tx.type is TxType.TRANSFER:
        # Not allowable, but the fee tokens are still disposed of.
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))

    elif tx.type in (TxType.DEPOSIT, TxType.WITHDRAWAL):
        asset = tx.received_asset or tx.sent_asset
        if asset and not _is_gbp(asset):
            out.warnings.append(
                f"{tx.source}: unmatched {tx.type.value} of {asset} ignored - "
                "if it moved between your own wallets mark it 'transfer', "
                "otherwise classify it (income, gift, spend...)"
            )
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))


def normalize(txs: list[Transaction]) -> Normalized:
    out = Normalized()
    for tx in sorted(txs, key=lambda t: t.timestamp):
        try:
            normalize_tx(tx, out)
        except NormalizeError as e:
            out.errors.append(str(e))
    return out
