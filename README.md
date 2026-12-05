# cryptop

Self-hosted crypto tax calculator for **UK Capital Gains Tax**, designed to run on
TrueNAS / Dockge. Takes a Koinly transaction-history export (or cryptop's own
generic CSV format) and applies HMRC's matching rules itself.

> Not tax advice. Check results against your own records, and with an adviser for
> anything unusual.

## What it does

- **UK matching rules** (HMRC Cryptoassets Manual CRYPTO22200+):
  same-day rule → bed-and-breakfast (30 days after) → Section 104 pool.
- UK tax years (6 Apr–5 Apr), dated in UK local time (BST-aware).
- Annual exempt amount per year; 2024/25 gains split either side of 30 Oct 2024 (SA108).
- Fees: added to cost on GBP buys, deducted from proceeds on disposals; crypto paid as
  fees (including transfer/network fees) is treated as a disposal.
- Income (staking, airdrops etc.) reported separately and added to the pool at value.
- Pairs withdrawal + deposit rows Koinly didn't link into transfers between your own wallets.
- Groups the remaining unlabelled deposits/withdrawals by description; pick a treatment per
  group in the web UI (income, gift/bonus at market value, zero cost, transfer, spend, gift).
  Rules are stored in `<data>/rules.json`. Starting rules: card cashback = gift/bonus,
  Crypto Earn = income.
- Warns about overselling, lost funds and rows Koinly itself flags.

## Usage

```bash
PYTHONPATH=src python3 -m cryptop report data/koinly.csv            # all years
PYTHONPATH=src python3 -m cryptop report data/koinly.csv --year 2024 -v --csv out.csv
```

### Web UI

```bash
CRYPTOP_DATA=./data PYTHONPATH=src python3 -m cryptop serve   # http://localhost:8080
```

### TrueNAS / Dockge

A GitHub Action builds `ghcr.io/fredcress/improved-broccoli:latest` (amd64 + arm64)
on every push to `main`, after the tests pass.

1. On TrueNAS create a dataset for the data, e.g. `/mnt/tank/improved-broccoli`,
   writable by the `apps` user (568).
2. In Dockge: **+ Compose**, name it `cryptop`, paste `compose.yaml`, and in the
   `.env` box set `DATA_PATH=/mnt/tank/improved-broccoli` (optionally `PORT`,
   `PUID`, `PGID`, `CRYPTOP_PASSWORD`), then **Deploy**.
3. Open `http://<truenas-ip>:8765`, upload your Koinly CSV.

Keep it on your LAN or behind a VPN (Tailscale etc.). Set `CRYPTOP_PASSWORD` to
require a password (login page, stays logged in for 30 days; changing the password
logs everyone out).

## Koinly export

Export your full transaction list as CSV with **GBP** as the base currency. Both
Koinly layouts are understood (`From/To Amount` and `Sent/Received Amount`).
Koinly's transfer matching and GBP values are used (`Net Value`, falling back to
`Net Worth Amount`); deleted rows are skipped, and rows Koinly flags with missing
rates, negative balances or missing cost basis are reported as warnings.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

## Layout

```
src/cryptop/
  importers/koinly.py   Koinly CSV -> Transactions
  importers/generic.py  cryptop generic CSV -> Transactions
  normalize.py          Transactions -> acquisitions / disposals / income
  uk/matching.py        same-day, B&B, Section 104
  uk/taxyear.py         tax years, exempt amounts
  report.py, cli.py     summaries and command line
  web.py, ui.py         web server and pages (standard library only)
```
