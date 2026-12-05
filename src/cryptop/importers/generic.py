"""Generic CSV importer - cryptop's own universal format.

Columns (header row required; unknown columns are ignored, empty cells allowed):

    date              ISO 8601, e.g. 2024-05-01T13:45:00Z (no offset = UTC)
    type              trade | transfer | income | spend | gift_out | gift_in | deposit | withdrawal
    sent_amount, sent_asset
    received_amount, received_asset
    fee_amount, fee_asset
    value_gbp         market value of the transaction (not needed if one side is GBP)
    fee_value_gbp     market value of a crypto fee (derived if fee is in a traded asset)
    label             free text, e.g. staking / airdrop / mining
    description, txhash, wallet

Exchange-specific importers should convert their export into these Transactions.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..models import Transaction, TxType

TYPE_ALIASES = {"buy": "trade", "sell": "trade", "swap": "trade", "exchange": "trade"}


class ImportError_(ValueError):
    pass


def _dec(v: str | None, where: str) -> Decimal | None:
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        raise ImportError_(f"{where}: not a number: {v!r}") from None


def _asset(v: str | None) -> str | None:
    v = (v or "").strip().upper()
    return v or None


def _ts(v: str, where: str) -> datetime:
    v = (v or "").strip()
    try:
        ts = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise ImportError_(f"{where}: bad date {v!r} (use ISO 8601)") from None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def read_rows(rows, source: str) -> tuple[list[Transaction], list[str]]:
    txs, errors = [], []
    for i, row in enumerate(rows, start=2):  # header is line 1
        where = f"{source}:{i}"
        row = {(k or "").strip().lower(): v for k, v in row.items()}
        try:
            raw_type = (row.get("type") or "").strip().lower()
            raw_type = TYPE_ALIASES.get(raw_type, raw_type)
            try:
                tx_type = TxType(raw_type)
            except ValueError:
                raise ImportError_(f"{where}: unknown type {raw_type!r}") from None
            txs.append(Transaction(
                timestamp=_ts(row.get("date"), where),
                type=tx_type,
                sent_amount=_dec(row.get("sent_amount"), where),
                sent_asset=_asset(row.get("sent_asset")),
                received_amount=_dec(row.get("received_amount"), where),
                received_asset=_asset(row.get("received_asset")),
                fee_amount=_dec(row.get("fee_amount"), where),
                fee_asset=_asset(row.get("fee_asset")),
                value_gbp=_dec(row.get("value_gbp"), where),
                fee_value_gbp=_dec(row.get("fee_value_gbp"), where),
                label=(row.get("label") or "").strip(),
                description=(row.get("description") or "").strip(),
                txhash=(row.get("txhash") or "").strip(),
                wallet=(row.get("wallet") or "").strip(),
                source=where,
            ))
        except ImportError_ as e:
            errors.append(str(e))
    return txs, errors


def read_csv(path: str | Path) -> tuple[list[Transaction], list[str]]:
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        return read_rows(csv.DictReader(f), path.name)
