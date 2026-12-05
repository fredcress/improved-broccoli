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
    "sent_amount": ["sent amount", "from amount"],
    "sent_asset": ["sent currency", "from currency"],
    "received_amount": ["received amount", "to amount"],
    "received_asset": ["received currency", "to currency"],
    "fee_amount": ["fee amount"],
    "fee_asset": ["fee currency"],
    # Koinly's computed value, in the account's base currency
    "net_value": ["net value", "net value gbp"],
    "fee_value": ["fee value", "fee value gbp"],
    "value_currency": ["value currency"],
    # user-entered/imported worth, with its own currency
    "net_worth_amount": ["net worth amount", "value"],
    "net_worth_currency": ["net worth currency"],
    "fee_worth_amount": ["fee worth amount"],
    "fee_worth_currency": ["fee worth currency"],
    "description": ["description", "note"],
    "txhash": ["txhash", "tx hash", "transaction hash"],
    "sending_wallet": ["sending wallet", "from wallet"],
    "receiving_wallet": ["receiving wallet", "to wallet"],
    "deleted": ["deleted"],
    "id": ["id"],
    "parent_id": ["parent id"],
    "missing_rates": ["missing rates"],
    "negative_balances": ["negative balances"],
    "missing_cost_basis": ["missing cost basis"],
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
    h = re.sub(r"\(read-only\)", "", h)
    h = re.sub(r"\butc read-only\b", "utc", h)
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
    return ({"sent currency", "received currency"} <= norm
            or {"from currency", "to currency"} <= norm)


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"true", "yes", "1", "y", "t"}


def _gbp_value(amount: str | None, currency: str | None, where: str, what: str) -> Decimal | None:
    """Return amount as GBP, or None if empty. A non-GBP currency is an error."""
    a = _dec(amount, where)
    if a is None:
        return None
    cur = _asset(currency) or ""  # "GBP;12" -> "GBP"
    if cur and cur != "GBP":
        raise KoinlyImportError(f"{where}: {what} is in {cur}, not GBP - set Koinly's "
                                "base currency to GBP and re-export")
    return a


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
    if not ({"net_value", "net_worth_amount"} & cols.keys()):
        warnings.append(f"{source}: no value column found - crypto-to-crypto rows will fail")

    def get(row, field):
        c = cols.get(field)
        return row.get(c) if c else None

    flagged = {"missing_rates": [], "negative_balances": [], "missing_cost_basis": []}
    children = 0
    for i, row in enumerate(rows, start=2):
        where = f"{source}:{i}"
        try:
            if _truthy(get(row, "deleted")):
                continue
            sent_asset = _asset(get(row, "sent_asset"))
            received_asset = _asset(get(row, "received_asset"))
            label = (get(row, "label") or "").strip()
            tx_type = _classify(get(row, "type") or "", label, sent_asset, received_asset,
                                where, warnings)
            if tx_type is None:
                continue
            for flag in flagged:
                if _truthy(get(row, flag)):
                    flagged[flag].append(where)
            if (get(row, "parent_id") or "").strip():
                children += 1

            # Prefer Koinly's computed value; fall back to the stored net worth.
            value = _gbp_value(get(row, "net_value"), get(row, "value_currency"),
                               where, "net value")
            if value is None:
                value = _gbp_value(get(row, "net_worth_amount"),
                                   get(row, "net_worth_currency"), where, "net worth")
            fee_value = _gbp_value(get(row, "fee_value"), get(row, "value_currency"),
                                   where, "fee value")
            if fee_value is None:
                fee_value = _gbp_value(get(row, "fee_worth_amount"),
                                       get(row, "fee_worth_currency"), where, "fee worth")

            wallet = " -> ".join(w for w in [(get(row, "sending_wallet") or "").strip(),
                                             (get(row, "receiving_wallet") or "").strip()] if w)
            txid = (get(row, "id") or "").strip()
            txs.append(Transaction(
                timestamp=_ts(get(row, "date"), where),
                type=tx_type,
                sent_amount=_dec(get(row, "sent_amount"), where),
                sent_asset=sent_asset,
                received_amount=_dec(get(row, "received_amount"), where),
                received_asset=received_asset,
                fee_amount=_dec(get(row, "fee_amount"), where),
                fee_asset=_asset(get(row, "fee_asset")),
                value_gbp=value,
                fee_value_gbp=fee_value,
                label=label,
                description=(get(row, "description") or "").strip(),
                txhash=(get(row, "txhash") or "").strip(),
                wallet=wallet,
                source=f"{where}" + (f" (koinly {txid})" if txid else ""),
            ))
        except KoinlyImportError as e:
            errors.append(str(e))

    names = {"missing_rates": "missing rates", "negative_balances": "negative balances",
             "missing_cost_basis": "missing cost basis"}
    for flag, rows_ in flagged.items():
        if rows_:
            sample = ", ".join(rows_[:5]) + (" ..." if len(rows_) > 5 else "")
            warnings.append(f"Koinly flagged {len(rows_)} row(s) with {names[flag]}: {sample}")
    if children:
        warnings.append(f"{children} row(s) have a Parent ID (grouped in Koinly) - counted "
                        "individually; check totals against Koinly if they differ")
    return txs, errors, warnings


def _skip_preamble(f) -> list[str]:
    """Koinly sometimes puts title lines above the header row; skip to the header."""
    lines = f.read().splitlines()
    for idx, line in enumerate(lines):
        if "date" in line.lower() and "type" in line.lower():
            return lines[idx:]
    return lines


def sniff_delimiter(header_line: str) -> str:
    """Koinly exports are comma-separated, but copies via spreadsheets may use tabs/semicolons."""
    return max([",", "\t", ";"], key=header_line.count)


def read_csv(path: str | Path):
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        lines = _skip_preamble(f)
    delim = sniff_delimiter(lines[0]) if lines else ","
    reader = csv.DictReader(lines, delimiter=delim)
    return read_rows(reader, reader.fieldnames or [], path.name)
