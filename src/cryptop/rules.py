"""Classification rules for deposits/withdrawals Koinly left unlabelled.

A rule says: a deposit (or withdrawal) whose description contains `match`
(case-insensitive, after the same clean-up used for grouping) is treated as `action`.
Rules are stored as JSON in <data>/rules.json and edited from the web UI.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .models import ZERO, Transaction, TxType

ACTIONS = {
    "deposit": {
        "purchase": "Purchase - bought (e.g. by card); cost = market value",
        "income": "Income - taxed as income; value becomes the cost",
        "gift_in": "Gift / bonus / cashback - not income; cost = market value",
        "zero_cost": "Zero cost - cautious; full value taxed as gain when sold",
        "transfer": "Own-wallet transfer - ignore",
    },
    "withdrawal": {
        "spend": "Spent or sold elsewhere - disposal at market value",
        "gift_out": "Gift - disposal at market value",
        "transfer": "Own-wallet transfer - coins stay in the pool",
    },
}

# Starting rules, written to rules.json on first run (the user's own decisions).
DEFAULT_RULES = [
    {"direction": "deposit", "match": "card cashback", "action": "gift_in"},
    {"direction": "deposit", "match": "crypto earn", "action": "income"},
]

_NOISE = re.compile(r"0x[0-9a-fA-F]{6,}|\b[0-9A-Za-z]{25,}\b|\d[\d.,]*")


def clean_description(t: Transaction) -> str:
    """Description with addresses, hashes and numbers replaced, for grouping/matching."""
    return " ".join(_NOISE.sub("#", t.description or t.label or "").split()) or NO_DESCRIPTION


NO_DESCRIPTION = "(no description)"


@dataclass
class Rule:
    direction: str  # "deposit" | "withdrawal"
    match: str      # lower-case substring of the cleaned description
    action: str
    asset: str = ""  # optional: only this coin

    def applies(self, t: Transaction) -> bool:
        if t.type.value != self.direction:
            return False
        if self.asset and (t.received_asset or t.sent_asset) != self.asset:
            return False
        return self.match in clean_description(t).lower()


def validate(direction: str, match: str, action: str, asset: str = "") -> Rule:
    if direction not in ACTIONS:
        raise ValueError(f"unknown direction {direction!r}")
    if action not in ACTIONS[direction]:
        raise ValueError(f"action {action!r} not allowed for {direction} "
                         f"(allowed: {', '.join(ACTIONS[direction])})")
    match = " ".join(match.lower().split())
    asset = asset.strip().upper()
    if not match:
        raise ValueError("match text is empty")
    if match == NO_DESCRIPTION and not asset:
        raise ValueError("a rule for rows with no description must name a coin")
    return Rule(direction, match, action, asset)


def from_json(text: str) -> list[Rule]:
    data = json.loads(text or "[]")
    if not isinstance(data, list):
        raise ValueError("rules must be a JSON list")
    out = []
    for i, r in enumerate(data, 1):
        if not isinstance(r, dict):
            raise ValueError(f"rule {i} is not an object")
        try:
            out.append(validate(r.get("direction", ""), r.get("match", ""),
                                r.get("action", ""), r.get("asset", "") or ""))
        except ValueError as exc:
            raise ValueError(f"rule {i}: {exc}") from None
    return out


def load(path: Path) -> list[Rule]:
    if not path.exists():
        rules = [validate(**r) for r in DEFAULT_RULES]
        try:
            save(path, rules)
        except OSError:
            pass
        return rules
    return from_json(path.read_text())


def to_json(rules: list[Rule]) -> str:
    out = []
    for r in rules:
        d = {"direction": r.direction, "match": r.match, "action": r.action}
        if r.asset:
            d["asset"] = r.asset
        out.append(d)
    return json.dumps(out, indent=2)


def save(path: Path, rules: list[Rule]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(to_json(rules))
    os.replace(tmp, path)


def apply(txs: list[Transaction], rules: list[Rule]) -> tuple[list[Transaction], dict[int, int]]:
    """Reclassify unlabelled deposits/withdrawals. Returns new list and hits per rule index."""
    hits = {i: 0 for i in range(len(rules))}
    out = []
    for t in txs:
        if t.type in (TxType.DEPOSIT, TxType.WITHDRAWAL):
            for i, r in enumerate(rules):
                if r.applies(t):
                    hits[i] += 1
                    t = _reclassify(t, r.action)
                    break
        out.append(t)
    return out, hits


def _reclassify(t: Transaction, action: str) -> Transaction:
    label = t.label or t.description
    if action == "income":
        return dataclasses.replace(t, type=TxType.INCOME, label=label)
    if action in ("gift_in", "purchase"):
        return dataclasses.replace(t, type=TxType.GIFT_IN, label=label)
    if action == "zero_cost":
        return dataclasses.replace(t, type=TxType.GIFT_IN, value_gbp=ZERO, label=label)
    if action == "transfer":
        return dataclasses.replace(t, type=TxType.TRANSFER)
    if action == "spend":
        return dataclasses.replace(t, type=TxType.SPEND, label=label)
    if action == "gift_out":
        return dataclasses.replace(t, type=TxType.GIFT_OUT, label=label)
    raise ValueError(action)
