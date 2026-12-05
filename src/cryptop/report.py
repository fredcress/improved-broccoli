"""Build per-tax-year UK CGT summaries from matched disposals."""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .importers import generic, koinly
from .models import ZERO, Disposal, EventKind, IncomeEvent, Pool, TaxEvent, Transaction
from .normalize import normalize
from .rules import clean_description
from .uk import taxyear
from .uk.matching import match_all


@dataclass
class YearSummary:
    year: int
    disposals: list[Disposal] = field(default_factory=list)
    income: list[IncomeEvent] = field(default_factory=list)

    @property
    def label(self) -> str:
        return taxyear.label(self.year)

    @property
    def proceeds(self) -> Decimal:
        return sum((d.proceeds for d in self.disposals), ZERO)

    @property
    def costs(self) -> Decimal:
        return sum((d.cost + d.fees for d in self.disposals), ZERO)

    @property
    def gains(self) -> Decimal:
        return sum((d.gain for d in self.disposals if d.gain > 0), ZERO)

    @property
    def losses(self) -> Decimal:
        return sum((-d.gain for d in self.disposals if d.gain < 0), ZERO)

    @property
    def net(self) -> Decimal:
        return self.gains - self.losses

    @property
    def exempt_amount(self) -> Decimal | None:
        return taxyear.ANNUAL_EXEMPT_AMOUNT.get(self.year)

    @property
    def income_total(self) -> Decimal:
        return sum((i.gbp for i in self.income), ZERO)

    def net_split_2024(self) -> tuple[Decimal, Decimal] | None:
        """For 2024/25: net gain before and from 30 Oct 2024 (SA108 asks for both)."""
        if self.year != 2024:
            return None
        before = sum((d.gain for d in self.disposals if d.day < taxyear.RATE_CHANGE_2024), ZERO)
        after = sum((d.gain for d in self.disposals if d.day >= taxyear.RATE_CHANGE_2024), ZERO)
        return before, after


@dataclass
class MovementGroup:
    """Unmatched deposits or withdrawals sharing type, asset and description."""
    type: str
    asset: str
    description: str
    count: int = 0
    qty: Decimal = ZERO
    gbp: Decimal = ZERO
    first: object = None
    last: object = None
    rows: list[str] = field(default_factory=list)


@dataclass
class Report:
    years: dict[int, YearSummary]
    pools: dict[str, Pool]
    warnings: list[str]
    errors: list[str]
    movements: list[MovementGroup] = field(default_factory=list)
    paired: int = 0
    rule_hits: dict[int, int] = field(default_factory=dict)
    events: list[TaxEvent] = field(default_factory=list)
    unmatched: list[Transaction] = field(default_factory=list)

    @property
    def assets(self) -> list[str]:
        return sorted({ev.asset for ev in self.events}
                      | {t.received_asset or t.sent_asset for t in self.unmatched})


@dataclass
class LedgerLine:
    day: object
    kind: str          # acquisition / disposal / ignored deposit / ignored withdrawal
    qty: Decimal
    gbp: Decimal | None
    note: str
    source: str
    balance: Decimal   # running pool quantity (ignored movements do not change it)


def ledger(report: "Report", asset: str) -> list[LedgerLine]:
    """Chronological movements of one asset with running balance, to locate gaps."""
    items = []
    for ev in report.events:
        if ev.asset == asset:
            acq = ev.kind is EventKind.ACQUISITION
            items.append((ev.day, 0 if acq else 1, ev.kind.value,
                          ev.qty if acq else -ev.qty, ev.gbp, ev.note, ev.source))
    for t in report.unmatched:
        if (t.received_asset or t.sent_asset) == asset:
            dep = t.type.value == "deposit"
            items.append((taxyear.uk_date(t.timestamp), 2, f"ignored {t.type.value}",
                          t.received_amount if dep else -(t.sent_amount or ZERO),
                          t.value_gbp, t.description, t.source))
    items.sort(key=lambda x: (x[0], x[1]))
    out, bal = [], ZERO
    for day, _, kind, qty, gbp, note, src in items:
        if not kind.startswith("ignored"):
            bal += qty
        out.append(LedgerLine(day, kind, qty, gbp, note, src, bal))
    return out


def group_movements(txs: list[Transaction]) -> list[MovementGroup]:
    groups: dict[tuple, MovementGroup] = {}
    for t in txs:
        asset = t.received_asset or t.sent_asset or "?"
        qty = t.received_amount or t.sent_amount or ZERO
        desc = clean_description(t)
        key = (t.type.value, asset, desc.lower())
        g = groups.setdefault(key, MovementGroup(t.type.value, asset, desc))
        g.count += 1
        g.qty += qty
        g.gbp += t.value_gbp or ZERO
        day = taxyear.uk_date(t.timestamp)
        g.first = day if g.first is None or day < g.first else g.first
        g.last = day if g.last is None or day > g.last else g.last
        if len(g.rows) < 5:
            g.rows.append(t.source.split(" ")[0])
    return sorted(groups.values(), key=lambda g: -g.gbp)


def load(paths: list[str | Path]) -> tuple[list[Transaction], list[str], list[str]]:
    """Read CSVs, auto-detecting Koinly exports vs cryptop's generic format."""
    txs, errors, warnings = [], [], []
    for p in paths:
        p = Path(p)
        with p.open("rb") as f:
            magic = f.read(4)
        if magic.startswith(b"PK"):
            errors.append(f"{p.name}: this is an Excel/zip file - export or save it as CSV")
            continue
        try:
            with p.open(newline="", encoding="utf-8-sig") as f:
                head = f.read(8192)
            words = re.split(r"[,\t;\r\n]", head)
            if koinly.looks_like_koinly(words):
                t, e, w = koinly.read_csv(p)
                warnings += w
            else:
                t, e = generic.read_csv(p)
        except UnicodeDecodeError:
            errors.append(f"{p.name}: not a UTF-8 text file - export it as CSV")
            continue
        except ValueError as exc:  # missing columns etc.
            errors.append(f"{p.name}: {exc}")
            continue
        if not t and not e:
            warnings.append(f"{p.name}: no taxable rows found")
        txs += t
        errors += e
    return txs, errors, warnings


def build(txs: list[Transaction], rules=None) -> Report:
    norm = normalize(txs, rules)
    results = match_all(norm.events)
    years: dict[int, YearSummary] = defaultdict(lambda: YearSummary(0))
    warnings = list(norm.warnings)
    for r in results.values():
        warnings += r.warnings
        for d in r.disposals:
            y = taxyear.tax_year(d.day)
            years.setdefault(y, YearSummary(y)).disposals.append(d)
    for inc in norm.income:
        y = taxyear.tax_year(inc.day)
        years.setdefault(y, YearSummary(y)).income.append(inc)
    for ys in years.values():
        ys.disposals.sort(key=lambda d: (d.day, d.asset))
    pools = {a: r.pool for a, r in results.items() if r.pool and r.pool.qty > 0}
    return Report(dict(sorted(years.items())), pools, warnings, norm.errors,
                  group_movements(norm.unmatched), norm.paired, norm.rule_hits,
                  norm.events, norm.unmatched)


def money(v: Decimal) -> str:
    return f"£{v.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def write_disposals_csv(ys: YearSummary, path: str | Path) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "asset", "quantity", "proceeds_gbp", "fees_gbp", "cost_gbp",
                    "gain_gbp", "matching"])
        for d in ys.disposals:
            rules = "; ".join(
                f"{m.rule} {m.qty}" + (f" (acq {m.acquired_on})" if m.acquired_on else "")
                for m in d.matches)
            w.writerow([d.day.isoformat(), d.asset, d.qty, f"{d.proceeds:.2f}", f"{d.fees:.2f}",
                        f"{d.cost:.2f}", f"{d.gain:.2f}", rules])
