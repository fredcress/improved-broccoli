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
    return " ".join(_NOISE.sub("#", t.description or t.label or "").split()) or "(no description)"


@dataclass
class Rule:
    direction: str  # "deposit" | "withdrawal"
    match: str      # lower-case substring of the cleaned description
    action: str

    def applies(self, t: Transaction) -> bool:
        return (t.type.value == self.direction
                and self.match in clean_description(t).lower())


def validate(direction: str, match: str, action: str) -> Rule:
    if direction not in ACTIONS:
        raise ValueError(f"unknown direction {direction!r}")
    if action not in ACTIONS[direction]:
        raise ValueError(f"action {action!r} not allowed for {direction}")
    match = " ".join(match.lower().split())
    if not match:
        raise ValueError("match text is empty")
    return Rule(direction, match, action)


def load(path: Path) -> list[Rule]:
    if not path.exists():
        rules = [validate(**r) for r in DEFAULT_RULES]
        try:
            save(path, rules)
        except OSError:
            pass
        return rules
    data = json.loads(path.read_text() or "[]")
    return [validate(r["direction"], r["match"], r["action"]) for r in data]


def save(path: Path, rules: list[Rule]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps([dataclasses.asdict(r) for r in rules], indent=2))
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
    if action == "gift_in":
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
