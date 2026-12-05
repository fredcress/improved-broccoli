"""Command line: python -m cryptop report FILE.csv [FILE.csv ...] [--year 2024] [--csv out.csv]"""
from __future__ import annotations

import argparse
import sys

from . import report as rpt
from .report import money
from .uk import taxyear


def cmd_report(args) -> int:
    txs, errors, warnings = rpt.load(args.files)
    rule_list = []
    if args.rules:
        from pathlib import Path
        from . import rules as rules_mod
        rule_list = rules_mod.load(Path(args.rules))
    r = rpt.build(txs, rule_list)
    errors += r.errors
    warnings += r.warnings

    years = [args.year] if args.year else list(r.years)
    for y in years:
        ys = r.years.get(y)
        if ys is None:
            print(f"\nTax year {taxyear.label(y)}: no activity")
            continue
        print(f"\n=== Tax year {ys.label} (6 Apr {y} - 5 Apr {y + 1}) ===")
        print(f"Disposals:            {len(ys.disposals)}")
        print(f"Disposal proceeds:    {money(ys.proceeds)}")
        print(f"Allowable costs:      {money(ys.costs)}")
        print(f"Gains:                {money(ys.gains)}")
        print(f"Losses:               {money(ys.losses)}")
        print(f"Net gain/loss:        {money(ys.net)}")
        if ys.exempt_amount is not None:
            print(f"Annual exempt amount: {money(ys.exempt_amount)}")
        split = ys.net_split_2024()
        if split:
            print(f"  net before 30 Oct 2024: {money(split[0])}")
            print(f"  net from 30 Oct 2024:   {money(split[1])}")
        if ys.income:
            print(f"Crypto income (misc): {money(ys.income_total)}  ({len(ys.income)} receipts)")
        if args.verbose:
            print("\n  date        asset   qty                proceeds      cost         gain")
            for d in ys.disposals:
                print(f"  {d.day}  {d.asset:<6} {str(d.qty):<18} {money(d.proceeds):>12} "
                      f"{money(d.cost + d.fees):>12} {money(d.gain):>12}")
        if args.csv:
            out = args.csv if len(years) == 1 else args.csv.replace(".csv", f"-{y}.csv")
            rpt.write_disposals_csv(ys, out)
            print(f"Disposals written to {out}")

    if r.pools:
        print("\n=== Section 104 pools (current holdings) ===")
        for a, p in sorted(r.pools.items()):
            print(f"  {a:<8} {str(p.qty):<24} cost {money(p.cost)}")

    if r.movements:
        n = sum(g.count for g in r.movements)
        print(f"\n=== Unclassified deposits/withdrawals: {n} rows in {len(r.movements)} groups "
              f"({r.paired} pairs auto-matched as transfers) ===")
        for g in r.movements:
            print(f"  {g.type:<10} {g.asset:<6} {g.count:>6}x {money(g.gbp):>12}  "
                  f"{g.first}..{g.last}  {g.description}")

    for label, items in (("Warnings", warnings), ("Errors", errors)):
        if items:
            print(f"\n{label} ({len(items)}):", file=sys.stderr)
            for m in items[:50]:
                print(f"  - {m}", file=sys.stderr)
            if len(items) > 50:
                print(f"  ... and {len(items) - 50} more", file=sys.stderr)
    return 1 if errors else 0


def cmd_serve(args) -> int:
    from .web import serve
    serve(args.host, args.port)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="cryptop", description="UK crypto CGT calculator")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report", help="compute CGT report from CSV files")
    rp.add_argument("files", nargs="+")
    rp.add_argument("--year", type=int, help="tax year start, e.g. 2024 for 2024/25")
    rp.add_argument("--csv", help="write disposals to this CSV")
    rp.add_argument("--rules", help="rules.json for unlabelled deposits/withdrawals "
                    "(created with defaults if missing)")
    rp.add_argument("-v", "--verbose", action="store_true", help="list every disposal")
    rp.set_defaults(func=cmd_report)
    sp = sub.add_parser("serve", help="run the web UI")
    sp.add_argument("--host", default="0.0.0.0")
    sp.add_argument("--port", type=int)
    sp.set_defaults(func=cmd_serve)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
