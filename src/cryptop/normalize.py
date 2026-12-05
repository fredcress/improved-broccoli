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

import bisect
import dataclasses
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from .models import FIAT, GBP, ZERO, EventKind, IncomeEvent, TaxEvent, Transaction, TxType
from .uk.taxyear import uk_date


class NormalizeError(ValueError):
    pass


@dataclass
class Normalized:
    events: list[TaxEvent] = field(default_factory=list)
    income: list[IncomeEvent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unmatched: list[Transaction] = field(default_factory=list)  # ignored deposits/withdrawals
    paired: int = 0  # withdrawal+deposit pairs turned into transfers
    rule_hits: dict[int, int] = field(default_factory=dict)  # rows reclassified per rule


def _is_gbp(asset: str | None) -> bool:
    return asset is not None and asset.upper() == GBP


def _is_fiat(asset: str | None) -> bool:
    return asset is not None and asset.upper() in FIAT


def _trade_value(tx: Transaction) -> Decimal:
    if _is_gbp(tx.sent_asset):
        return tx.sent_amount
    if _is_gbp(tx.received_asset):
        return tx.received_amount
    if tx.value_gbp is None:
        raise NormalizeError(f"{tx.source}: trade without a GBP side needs value_gbp")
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
    if not tx.fee_amount or _is_fiat(tx.fee_asset):
        return []
    return [TaxEvent(uk_date(tx.timestamp), tx.fee_asset, EventKind.DISPOSAL,
                     tx.fee_amount, fee_gbp, source=tx.source, note="fee")]


def normalize_tx(tx: Transaction, out: Normalized) -> None:
    day = uk_date(tx.timestamp)

    if tx.type is TxType.TRADE:
        if not (tx.sent_asset and tx.sent_amount and tx.received_asset and tx.received_amount):
            raise NormalizeError(f"{tx.source}: trade needs sent and received legs")
        if _is_fiat(tx.sent_asset) and _is_fiat(tx.received_asset):
            return  # currency exchange, e.g. EUR -> GBP: no crypto involved
        value = _trade_value(tx)
        fee = _fee_value(tx, value)
        if _is_fiat(tx.sent_asset):  # buy with GBP/EUR/...: fee adds to cost
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, value + fee, source=tx.source))
        else:
            out.events.append(TaxEvent(day, tx.sent_asset, EventKind.DISPOSAL,
                                       tx.sent_amount, value, fees=fee, source=tx.source))
            if not _is_fiat(tx.received_asset):
                out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                           tx.received_amount, value, source=tx.source))
        out.events.extend(_fee_disposal(tx, fee))

    elif tx.type is TxType.INCOME:
        if not (tx.received_asset and tx.received_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: income needs received leg and value_gbp")
        out.income.append(IncomeEvent(day, tx.received_asset, tx.received_amount,
                                      tx.value_gbp, tx.label, tx.source))
        if not _is_fiat(tx.received_asset):
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, tx.value_gbp, source=tx.source,
                                       note=tx.label or "income"))
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))

    elif tx.type is TxType.GIFT_IN:
        if not (tx.received_asset and tx.received_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: gift_in needs received leg and value_gbp")
        if not _is_fiat(tx.received_asset):
            out.events.append(TaxEvent(day, tx.received_asset, EventKind.ACQUISITION,
                                       tx.received_amount, tx.value_gbp, source=tx.source,
                                       note="gift received"))

    elif tx.type in (TxType.SPEND, TxType.GIFT_OUT):
        if not (tx.sent_asset and tx.sent_amount) or tx.value_gbp is None:
            raise NormalizeError(f"{tx.source}: {tx.type.value} needs sent leg and value_gbp")
        fee = _fee_value(tx, tx.value_gbp)
        if not _is_fiat(tx.sent_asset):
            out.events.append(TaxEvent(day, tx.sent_asset, EventKind.DISPOSAL, tx.sent_amount,
                                       tx.value_gbp, fees=fee, source=tx.source,
                                       note=tx.type.value))
        out.events.extend(_fee_disposal(tx, fee))

    elif tx.type is TxType.TRANSFER:
        # Not allowable, but the fee tokens are still disposed of.
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))

    elif tx.type in (TxType.DEPOSIT, TxType.WITHDRAWAL):
        asset = tx.received_asset or tx.sent_asset
        if asset and not _is_fiat(asset):
            out.unmatched.append(tx)
        out.events.extend(_fee_disposal(tx, _fee_value(tx, None)))


# A withdrawal and a deposit of the same asset are treated as one transfer between
# your own wallets when the deposit lands within this window and the amounts agree.
PAIR_AFTER = timedelta(hours=24)
PAIR_BEFORE = timedelta(hours=1)    # exchanges sometimes timestamp the deposit first
PAIR_MIN_RATIO = Decimal("0.95")    # deposit may be smaller by the network fee


def pair_transfers(txs: list[Transaction]) -> tuple[list[Transaction], int]:
    """Merge matching withdrawal/deposit rows into TRANSFER transactions."""
    deposits: dict[str, list[Transaction]] = defaultdict(list)
    for t in txs:
        if t.type is TxType.DEPOSIT and t.received_asset and t.received_amount:
            deposits[t.received_asset].append(t)
    for lst in deposits.values():
        lst.sort(key=lambda t: t.timestamp)
    times = {a: [t.timestamp for t in lst] for a, lst in deposits.items()}

    used: set[int] = set()
    merged: dict[int, Transaction] = {}
    withdrawals = sorted((t for t in txs if t.type is TxType.WITHDRAWAL
                          and t.sent_asset and t.sent_amount), key=lambda t: t.timestamp)
    for w in withdrawals:
        cands = deposits.get(w.sent_asset)
        if not cands:
            continue
        ts = times[w.sent_asset]
        lo = bisect.bisect_left(ts, w.timestamp - PAIR_BEFORE)
        hi = bisect.bisect_right(ts, w.timestamp + PAIR_AFTER)
        best, best_key = None, None
        for d in cands[lo:hi]:
            if id(d) in used:
                continue
            if not (w.sent_amount * PAIR_MIN_RATIO <= d.received_amount <= w.sent_amount):
                continue
            same_hash = bool(w.txhash) and w.txhash == d.txhash
            key = (not same_hash, abs(d.timestamp - w.timestamp),
                   w.sent_amount - d.received_amount)
            if best_key is None or key < best_key:
                best, best_key = d, key
        if best is not None:
            used.add(id(best))
            merged[id(w)] = dataclasses.replace(
                w, type=TxType.TRANSFER,
                received_amount=best.received_amount, received_asset=best.received_asset,
                source=f"{w.source} + {best.source}")

    out = []
    for t in txs:
        if id(t) in used:
            continue
        out.append(merged.get(id(t), t))
    return out, len(merged)


def normalize(txs: list[Transaction], rules=None) -> Normalized:
    """rules: list of cryptop.rules.Rule, applied to deposits/withdrawals left after pairing."""
    out = Normalized()
    txs, out.paired = pair_transfers(txs)
    if rules:
        from .rules import apply as apply_rules
        txs, out.rule_hits = apply_rules(txs, rules)
    for tx in sorted(txs, key=lambda t: t.timestamp):
        try:
            normalize_tx(tx, out)
        except NormalizeError as e:
            out.errors.append(str(e))
    return out
