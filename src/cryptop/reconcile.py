"""Compare cryptop's disposals with Koinly's capital gains report.

Koinly's "Capital gains report" CSV has one row per disposal (or per matched lot):
Date Sold, Date Acquired, Asset, Amount, Cost (GBP), Proceeds (GBP), Gain / loss, ...
Rows are aggregated by (UK day, coin) - the same unit cryptop uses, since HMRC treats
all disposals of a coin on one day as one - and lined up against cryptop's disposals.
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import ZERO
from .uk import taxyear

COLUMNS = {
    "date": ["date sold", "disposal date", "date disposed", "sold", "date"],
    "asset": ["asset", "currency", "coin", "asset name"],
    "qty": ["amount", "quantity", "amount sold", "qty"],
    "cost": ["cost gbp", "cost basis gbp", "cost", "cost basis", "allowable cost"],
    "proceeds": ["proceeds gbp", "proceeds", "disposal proceeds"],
    "gain": ["gain loss gbp", "gain loss", "gain gbp", "gain", "profit loss"],
}
REQUIRED = {"date", "asset", "cost", "proceeds"}
GAIN_TOLERANCE = Decimal("1")  # GBP; smaller gain differences are treated as rounding


class GainsReportError(ValueError):
    pass


@dataclass
class KoinlyDisposal:
    day: date
    asset: str
    qty: Decimal
    cost: Decimal
    proceeds: Decimal
    gain: Decimal
    source: str


def _norm(h: str) -> str:
    h = (h or "").strip().lower().replace("£", "gbp")
    return re.sub(r"[^a-z0-9]+", " ", h).strip()


def _num(v: str | None, where: str) -> Decimal | None:
    s = (v or "").strip()
    if not s or s in {"-", "–"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[£$€,\s()]|GBP", "", s, flags=re.I)
    if s.startswith("+"):
        s = s[1:]
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise GainsReportError(f"{where}: not a number: {v!r}") from None
    return -d if neg else d


_DATE_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                 "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
                 "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y",
                 "%d %b %Y %H:%M", "%d %b %Y", "%b %d, %Y %H:%M", "%b %d, %Y"]


def _day(v: str, where: str) -> date:
    """UK date of a Koinly timestamp. Explicit UTC is converted; otherwise the date is
    taken as shown (Koinly reports use the account's time zone, normally London)."""
    s = (v or "").strip()
    utc = False
    if s.upper().endswith(" UTC"):
        s, utc = s[:-4], True
    elif s.endswith("Z"):
        s, utc = s[:-1], True
    try:
        ts = datetime.fromisoformat(s)
        if ts.tzinfo:
            return taxyear.uk_date(ts)
    except ValueError:
        ts = None
        for f in _DATE_FORMATS:
            try:
                ts = datetime.strptime(s, f)
                break
            except ValueError:
                continue
        if ts is None:
            raise GainsReportError(f"{where}: unrecognised date {v!r}") from None
    return taxyear.uk_date(ts.replace(tzinfo=timezone.utc)) if utc else ts.date()


def _asset(v: str) -> str:
    return (v or "").strip().upper().split(";")[0].strip()


def parse(text: str, name: str = "report") -> tuple[list[KoinlyDisposal], list[str]]:
    """Parse one capital gains report. Returns rows and per-row errors."""
    lines = text.lstrip("﻿").splitlines()
    try:
        delim = csv.Sniffer().sniff("\n".join(lines[:20]), delimiters=",;\t").delimiter
    except csv.Error:
        delim = ","
    # skip any title lines above the header
    start = None
    for i, line in enumerate(lines[:30]):
        cells = {_norm(c) for c in next(csv.reader([line], delimiter=delim), [])}
        if cells & {"date sold", "disposal date", "date disposed"} or (
                "asset" in cells and "proceeds gbp" in cells | {"proceeds"}):
            start = i
            break
    if start is None:
        raise GainsReportError(
            f"{name}: no 'Date Sold' header found - is this Koinly's capital gains report? "
            "(Reports > Capital gains report > Export as CSV)")
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])), delimiter=delim)
    by_norm = {_norm(h): h for h in reader.fieldnames or []}
    cols = {}
    for f, aliases in COLUMNS.items():
        for a in aliases:
            if a in by_norm:
                cols[f] = by_norm[a]
                break
    missing = REQUIRED - cols.keys()
    if missing:
        raise GainsReportError(f"{name}: missing columns {sorted(missing)} "
                               f"(found: {', '.join(reader.fieldnames or [])})")
    rows, errors = [], []
    for n, raw in enumerate(reader, start=start + 2):
        where = f"{name}:{n}"
        get = lambda f: raw.get(cols[f]) if f in cols else None  # noqa: E731
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue
        dv = (get("date") or "").strip()
        if not dv or dv.lower().startswith("total"):
            continue
        try:
            day = _day(dv, where)
            cost = _num(get("cost"), where) or ZERO
            proceeds = _num(get("proceeds"), where) or ZERO
            gain = _num(get("gain"), where)
            q = _num(get("qty"), where) or ZERO
        except GainsReportError as exc:
            errors.append(str(exc))
            continue
        asset = _asset(get("asset") or "")
        if not asset:
            errors.append(f"{where}: no asset")
            continue
        rows.append(KoinlyDisposal(day, asset, q, cost, proceeds,
                                   proceeds - cost if gain is None else gain, where))
    return rows, errors


def load(paths: list[Path]) -> tuple[list[KoinlyDisposal], list[str], list[str]]:
    """Read all reports. Returns rows, errors and warnings (e.g. overlapping files)."""
    rows, errors, warnings = [], [], []
    years_by_file: dict[int, list[str]] = defaultdict(list)
    for p in paths:
        try:
            raw = Path(p).read_bytes()
            if raw[:2] == b"PK":
                raise GainsReportError(f"{Path(p).name}: this is an Excel/zip file - "
                                       "export the report as CSV")
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp1252")
            got, errs = parse(text, Path(p).name)
        except GainsReportError as exc:
            errors.append(str(exc))
            continue
        rows += got
        errors += errs
        for y in sorted({taxyear.tax_year(r.day) for r in got}):
            years_by_file[y].append(Path(p).name)
    for y, names in sorted(years_by_file.items()):
        if len(names) > 1:
            warnings.append(f"{taxyear.label(y)} appears in {len(names)} files "
                            f"({', '.join(names)}) - its disposals are counted twice. "
                            "Delete the extra file(s).")
    return rows, errors, warnings


# ---------------------------------------------------------------- comparison

@dataclass
class Side:
    qty: Decimal = ZERO
    cost: Decimal = ZERO
    proceeds: Decimal = ZERO
    gain: Decimal = ZERO
    count: int = 0

    def add(self, qty, cost, proceeds, gain):
        self.qty += qty
        self.cost += cost
        self.proceeds += proceeds
        self.gain += gain
        self.count += 1


@dataclass
class Line:
    day: date
    asset: str
    koinly: Side | None
    cryptop: Side | None
    hint: str = ""

    @property
    def gain_diff(self) -> Decimal:
        """cryptop minus Koinly."""
        return (self.cryptop.gain if self.cryptop else ZERO) - (
            self.koinly.gain if self.koinly else ZERO)

    @property
    def differs(self) -> bool:
        return (self.koinly is None or self.cryptop is None
                or abs(self.gain_diff) >= GAIN_TOLERANCE)

    @property
    def status(self) -> str:
        k, c = self.koinly, self.cryptop
        if k is None:
            return "only in cryptop"
        if c is None:
            return "only in Koinly"
        if not self.differs:
            return "same"
        qty_same = _close(k.qty, c.qty, Decimal("0.001"))
        if not qty_same:
            return "quantity differs"
        proc_same = abs(k.proceeds - c.proceeds) < GAIN_TOLERANCE
        cost_same = abs(k.cost - c.cost) < GAIN_TOLERANCE
        if proc_same and not cost_same:
            return "cost differs"
        if cost_same and not proc_same:
            return "proceeds differ"
        return "cost and proceeds differ"


def _close(a: Decimal, b: Decimal, rel: Decimal) -> bool:
    m = max(abs(a), abs(b))
    return m == 0 or abs(a - b) <= m * rel


@dataclass
class YearCompare:
    year: int
    lines: list[Line] = field(default_factory=list)

    @property
    def label(self) -> str:
        return taxyear.label(self.year)

    def total(self, side: str, attr: str) -> Decimal:
        return sum((getattr(getattr(l, side), attr) for l in self.lines
                    if getattr(l, side) is not None), ZERO)

    @property
    def koinly_gain(self) -> Decimal:
        return self.total("koinly", "gain")

    @property
    def cryptop_gain(self) -> Decimal:
        return self.total("cryptop", "gain")

    @property
    def diff(self) -> Decimal:
        return self.cryptop_gain - self.koinly_gain

    @property
    def differing(self) -> list[Line]:
        return sorted((l for l in self.lines if l.differs),
                      key=lambda l: (-abs(l.gain_diff), l.day))

    def by_asset(self) -> list[tuple[str, int, Decimal]]:
        """(coin, differing days, net gain difference), largest difference first."""
        acc: dict[str, list] = defaultdict(lambda: [0, ZERO])
        for l in self.lines:
            if l.differs:
                acc[l.asset][0] += 1
                acc[l.asset][1] += l.gain_diff
        return sorted(((a, n, d) for a, (n, d) in acc.items()), key=lambda t: -abs(t[2]))


def compare(disposals, koinly_rows: list[KoinlyDisposal]) -> dict[int, YearCompare]:
    """Line up cryptop disposals (models.Disposal) with Koinly rows, per tax year.
    Only tax years present in Koinly's report are compared."""
    k: dict[tuple, Side] = defaultdict(Side)
    for r in koinly_rows:
        k[(r.day, r.asset)].add(r.qty, r.cost, r.proceeds, r.gain)
    c: dict[tuple, Side] = defaultdict(Side)
    for d in disposals:
        c[(d.day, d.asset)].add(d.qty, d.cost + d.fees, d.proceeds, d.gain)
    years = {taxyear.tax_year(day) for day, _ in k}
    out = {y: YearCompare(y) for y in sorted(years)}
    for key in sorted(set(k) | set(c)):
        y = taxyear.tax_year(key[0])
        if y not in out:
            continue
        out[y].lines.append(Line(key[0], key[1], k.get(key), c.get(key)))
    for yc in out.values():
        _add_hints(yc, k, c)
    return out


def _add_hints(yc: YearCompare, k: dict, c: dict) -> None:
    for l in yc.lines:
        if l.koinly is None or l.cryptop is None:
            other = k if l.koinly is None else c
            mine = l.cryptop or l.koinly
            who = "Koinly" if l.koinly is None else "cryptop"
            for delta in (-1, 1):
                near = other.get((l.day + timedelta(days=delta), l.asset))
                if near and _close(near.qty, mine.qty, Decimal("0.02")):
                    l.hint = (f"{who} has a similar disposal on {l.day + timedelta(days=delta)}"
                              " - probably a time-zone difference around midnight")
                    break
            else:
                l.hint = ("cryptop has no disposal here - an unclassified withdrawal, or "
                          "something Koinly treats as a sale" if l.koinly is not None and l.cryptop is None
                          else "Koinly has no disposal here - e.g. crypto paid as a network "
                          "fee, a reversal or a rule treated differently")
        elif l.differs and l.status == "cost differs":
            l.hint = "same sale, different cost - the pool history before this date differs"
        elif l.differs and l.status == "quantity differs":
            l.hint = f"Koinly {l.koinly.qty.normalize():f} vs cryptop {l.cryptop.qty.normalize():f}"
