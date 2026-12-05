"""Importer for Koinly's transaction-history CSV export.

Koinly has already matched transfers between your own wallets and attached GBP
values, so we take its rows as-is and apply the UK matching rules ourselves.
Koinly's own cost-basis / gain columns are ignored (kept for reconciliation later).

Header names vary a little between Koinly versions and settings, so columns are
found by normalised name, with aliases. Make sure the export's base currency is GBP.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..models import Transaction, TxType

# canonical field -> accepted normalised header names
COLUMNS = {
    "date": ["date", "date utc", "datetime"],
    "type": ["type"],
    "label": ["label", "tag"],
    "sent_amount": ["sent amount"],
    "sent_asset": ["sent currency"],
    "received_amount": ["received amount"],
    "received_asset": ["received currency"],
    "fee_amount": ["fee amount"],
    "fee_asset": ["fee currency"],
    "value_gbp": ["net value", "net worth amount", "net value gbp", "value"],
    "fee_value_gbp": ["fee value", "fee value gbp"],
    "description": ["description", "note"],
    "txhash": ["txhash", "tx hash", "transaction hash"],
    "sending_wallet": ["sending wallet"],
    "receiving_wallet": ["receiving wallet"],
}

INCOME_LABELS = {"staking", "reward", "income", "other income", "airdrop", "mining",
                 "lending interest", "interest", "fork", "salary", "cashback"}
GIFT_LABELS = {"gift", "donation"}
SPEND_LABELS = {"cost", "payment", "spend"}
IGNORED_LABELS = {"swap"}  # treated as a normal transfer/trade

FIAT = {"GBP"}


class KoinlyImportError(ValueError):
    pass


def _norm_header(h: str) -> str:
    h = (h or "").strip().lower()
    h = re.sub(r"\((?:gbp|£)\)", " gbp", h)
    h = re.sub(r"[^a-z0-9]+", " ", h)
    return h.strip()


def _find_columns(headers: list[str]) -> dict[str, str]:
    by_norm = {_norm_header(h): h for h in headers}
    found = {}
    for field, aliases in COLUMNS.items():
        for a in aliases:
            if a in by_norm:
                found[field] = by_norm[a]
                break
    missing = {"date", "type"} - found.keys()
    if missing:
        raise KoinlyImportError(f"not a Koinly export - missing columns: {sorted(missing)}")
    return found


def looks_like_koinly(headers: list[str]) -> bool:
    norm = {_norm_header(h) for h in headers}
    return "sent currency" in norm and "received currency" in norm


def _dec(v: str | None, where: str) -> Decimal | None:
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        raise KoinlyImportError(f"{where}: not a number: {v!r}") from None


def _asset(v: str | None) -> str | None:
    # Koinly sometimes appends an internal id, e.g. "ETH;1234" - keep the symbol.
    v = (v or "").strip().upper().split(";")[0].strip()
    return v or None


def _ts(v: str, where: str) -> datetime:
    v = (v or "").strip()
    if v.upper().endswith(" UTC"):
        v = v[:-4]
    v = v.replace("Z", "+00:00")
    try:
        ts = datetime.fromisoformat(v)
    except ValueError:
        raise KoinlyImportError(f"{where}: unrecognised date {v!r}") from None
    # Koinly exports in UTC; treat naive timestamps as UTC.
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _classify(kind: str, label: str, sent: str | None, received: str | None,
              where: str, warnings: list[str]) -> TxType | None:
    """Map Koinly type+label to a TxType. None means: no tax effect, skip."""
    kind = kind.strip().lower().replace(" ", "_")
    label = label.strip().lower()

    if kind in {"exchange", "trade", "buy", "sell", "swap"}:
        # A "trade" between fiat and fiat is irrelevant
        if (sent in FIAT or sent is None) and (received in FIAT or received is None):
            return None
        return TxType.TRADE
    if kind == "transfer":
        return TxType.TRANSFER
    if kind in {"fiat_deposit", "fiat_withdrawal"}:
        return None
    if kind in {"crypto_deposit", "deposit"}:
        if label in INCOME_LABELS:
            return TxType.INCOME
        if label in GIFT_LABELS:
            return TxType.GIFT_IN
        if received in FIAT:
            return None
        return TxType.DEPOSIT
    if kind in {"crypto_withdrawal", "withdrawal"}:
        if label in GIFT_LABELS:
            if label == "donation":
                warnings.append(f"{where}: donation treated as a gift (disposal at market "
                                "value); gifts to UK charities are no-gain/no-loss - review")
            return TxType.GIFT_OUT
        if label in SPEND_LABELS:
            return TxType.SPEND
        if label in {"lost", "stolen"}:
            warnings.append(f"{where}: {label} funds ignored - not a disposal unless you "
                            "make a negligible value claim; review with an adviser")
            return None
        if sent in FIAT:
            return None
        return TxType.WITHDRAWAL
    raise KoinlyImportError(f"{where}: unknown Koinly type {kind!r} (label {label!r})")


def read_rows(rows, headers: list[str], source: str):
    cols = _find_columns(headers)
    txs: list[Transaction] = []
    errors: list[str] = []
    warnings: list[str] = []
    if "value_gbp" not in cols:
        warnings.append(f"{source}: no Net Value column found - crypto-to-crypto rows will fail")

    def get(row, field):
        c = cols.get(field)
        return row.get(c) if c else None

    for i, row in enumerate(rows, start=2):
        where = f"{source}:{i}"
        try:
            sent_asset = _asset(get(row, "sent_asset"))
            received_asset = _asset(get(row, "received_asset"))
            label = (get(row, "label") or "").strip()
            tx_type = _classify(get(row, "type") or "", label, sent_asset, received_asset,
                                where, warnings)
            if tx_type is None:
                continue
            wallet = " -> ".join(w for w in [(get(row, "sending_wallet") or "").strip(),
                                             (get(row, "receiving_wallet") or "").strip()] if w)
            txs.append(Transaction(
                timestamp=_ts(get(row, "date"), where),
                type=tx_type,
                sent_amount=_dec(get(row, "sent_amount"), where),
                sent_asset=sent_asset,
                received_amount=_dec(get(row, "received_amount"), where),
                received_asset=received_asset,
                fee_amount=_dec(get(row, "fee_amount"), where),
                fee_asset=_asset(get(row, "fee_asset")),
                value_gbp=_dec(get(row, "value_gbp"), where),
                fee_value_gbp=_dec(get(row, "fee_value_gbp"), where),
                label=label,
                description=(get(row, "description") or "").strip(),
                txhash=(get(row, "txhash") or "").strip(),
                wallet=wallet,
                source=where,
            ))
        except KoinlyImportError as e:
            errors.append(str(e))
    return txs, errors, warnings


def _skip_preamble(f) -> list[str]:
    """Koinly sometimes puts title lines above the header row; skip to the header."""
    lines = f.read().splitlines()
    for idx, line in enumerate(lines):
        if "date" in line.lower() and "type" in line.lower():
            return lines[idx:]
    return lines


def read_csv(path: str | Path):
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        lines = _skip_preamble(f)
    reader = csv.DictReader(lines)
    return read_rows(reader, reader.fieldnames or [], path.name)
