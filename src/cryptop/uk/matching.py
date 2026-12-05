"""UK share-identification rules for cryptoassets (HMRC Cryptoassets Manual CRYPTO22200+).

Disposals are matched against acquisitions of the same asset, in this order:
  1. Same-day rule: acquisitions on the same day as the disposal.
  2. Bed-and-breakfast rule: acquisitions in the 30 days *after* the disposal,
     earliest first.
  3. Section 104 pool: everything else, at average cost.

All acquisitions on one day count as a single acquisition, and all disposals
on one day as a single disposal.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from ..models import ZERO, Disposal, EventKind, Match, Pool, TaxEvent

BNB_DAYS = 30


@dataclass
class AssetResult:
    asset: str
    disposals: list[Disposal] = field(default_factory=list)
    pool: Pool | None = None
    warnings: list[str] = field(default_factory=list)


def _share(total: Decimal, part: Decimal, whole: Decimal) -> Decimal:
    return total * part / whole if whole else ZERO


def match_asset(asset: str, events: list[TaxEvent]) -> AssetResult:
    acq_qty: dict[date, Decimal] = defaultdict(lambda: ZERO)
    acq_cost: dict[date, Decimal] = defaultdict(lambda: ZERO)
    disposals: dict[date, Disposal] = {}

    for e in events:
        if e.asset != asset:
            raise ValueError(f"event for {e.asset} passed to match_asset({asset})")
        if e.qty <= 0:
            continue
        if e.kind is EventKind.ACQUISITION:
            acq_qty[e.day] += e.qty
            acq_cost[e.day] += e.gbp
        else:
            d = disposals.setdefault(e.day, Disposal(e.day, asset, ZERO, ZERO, ZERO))
            d.qty += e.qty
            d.proceeds += e.gbp
            d.fees += e.fees

    acq_left = dict(acq_qty)
    disp_left = {d: disp.qty for d, disp in disposals.items()}

    def take(disp: Disposal, rule: str, qty: Decimal, cost: Decimal, acquired_on: date | None):
        disp.matches.append(Match(
            rule=rule,
            qty=qty,
            cost=cost,
            proceeds=_share(disp.proceeds, qty, disp.qty),
            fees=_share(disp.fees, qty, disp.qty),
            acquired_on=acquired_on,
        ))
        disp_left[disp.day] -= qty

    # 1. Same-day rule - takes priority over B&B for every day, so run it first.
    for day, disp in disposals.items():
        if acq_left.get(day, ZERO) > 0:
            q = min(disp_left[day], acq_left[day])
            take(disp, "same-day", q, _share(acq_cost[day], q, acq_qty[day]), day)
            acq_left[day] -= q

    # 2. Bed-and-breakfast: acquisitions within 30 days after, earliest disposal first.
    acq_days = sorted(acq_qty)
    for day in sorted(disposals):
        disp = disposals[day]
        for a in acq_days:
            if disp_left[day] <= 0:
                break
            if not (day < a <= day + timedelta(days=BNB_DAYS)):
                continue
            if acq_left[a] <= 0:
                continue
            q = min(disp_left[day], acq_left[a])
            take(disp, "bed-and-breakfast", q, _share(acq_cost[a], q, acq_qty[a]), a)
            acq_left[a] -= q

    # 3. Section 104 pool, walked chronologically.
    result = AssetResult(asset)
    pool = Pool(asset)
    for day in sorted(set(acq_qty) | set(disposals)):
        left = acq_left.get(day, ZERO)
        if left > 0:
            pool.qty += left
            pool.cost += _share(acq_cost[day], left, acq_qty[day])
        need = disp_left.get(day, ZERO)
        if need > 0:
            disp = disposals[day]
            from_pool = min(need, pool.qty)
            if from_pool > 0:
                cost = _share(pool.cost, from_pool, pool.qty)
                take(disp, "s104", from_pool, cost, None)
                pool.qty -= from_pool
                pool.cost -= cost
            shortfall = need - from_pool
            if shortfall > 0:
                result.warnings.append(
                    f"{day} {asset}: disposed of {shortfall} more than held - "
                    "treated as zero cost. Missing an import or an acquisition?"
                )
                take(disp, "unmatched", shortfall, ZERO, None)

    result.disposals = [disposals[d] for d in sorted(disposals)]
    result.pool = pool
    return result


def match_all(events: list[TaxEvent]) -> dict[str, AssetResult]:
    by_asset: dict[str, list[TaxEvent]] = defaultdict(list)
    for e in events:
        by_asset[e.asset].append(e)
    return {a: match_asset(a, evs) for a, evs in sorted(by_asset.items())}
