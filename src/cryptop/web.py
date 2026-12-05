"""Minimal web UI (standard library only).

Environment:
    CRYPTOP_DATA      data directory (default /data); uploads go in <data>/imports
    CRYPTOP_PORT      port to listen on (default 8080)
    CRYPTOP_PASSWORD  optional - if set, HTTP basic auth is required (any username)
"""
from __future__ import annotations

import base64
import hmac
import html
import io
import os
import re
import csv
from email.parser import BytesParser
from email.policy import HTTP
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import __version__
from . import report as rpt
from . import rules as rules_mod
from .report import money
from .uk import taxyear

MAX_UPLOAD = 100 * 1024 * 1024
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

e = html.escape


def data_dir() -> Path:
    return Path(os.environ.get("CRYPTOP_DATA", "/data"))


def imports_dir() -> Path:
    d = data_dir() / "imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def import_files() -> list[Path]:
    return sorted(p for p in imports_dir().glob("*.csv") if p.is_file())


def rules_path() -> Path:
    return data_dir() / "rules.json"


def load_rules() -> list:
    return rules_mod.load(rules_path())


def compute():
    files = import_files()
    txs, errors, warnings = rpt.load(files)
    try:
        rules = load_rules()
    except (ValueError, KeyError) as exc:
        rules = []
        errors = errors + [f"rules.json is invalid and was ignored: {exc}"]
    r = rpt.build(txs, rules)
    return files, r, errors + r.errors, warnings + r.warnings, rules


CSS = """
:root{--bg:#f7f7f5;--fg:#1d1d1b;--muted:#6b6b66;--card:#fff;--line:#e4e4df;
--accent:#2f5d50;--gain:#1f7a4d;--loss:#b3402f;--warn:#8a6100}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ececea;--muted:#9a9a94;
--card:#1f1f1d;--line:#33332f;--accent:#7fb8a4;--gain:#5cc28e;--loss:#ec7d6a;--warn:#e0b450}}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--fg)}
header{padding:20px 32px;border-bottom:1px solid var(--line);display:flex;align-items:baseline;gap:16px}
header h1{margin:0;font-size:20px} header span{color:var(--muted);font-size:13px}
main{max-width:1200px;margin:0 auto;padding:24px 32px 64px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 24px;margin-bottom:20px}
h2{margin:0 0 12px;font-size:16px}
.muted{color:var(--muted)}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.gain{color:var(--gain)} .loss{color:var(--loss)}
tr.muted td{color:var(--muted)}
a{color:var(--accent)}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px}
.tabs a{padding:6px 12px;border:1px solid var(--line);border-radius:999px;text-decoration:none;color:var(--fg);background:var(--card)}
.tabs a.on{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.stat{border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.stat b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.stat small{color:var(--muted)}
form.inline{display:inline}
button,input[type=file],select{font:inherit}
button{padding:6px 14px;border-radius:6px;border:1px solid var(--accent);background:var(--accent);color:var(--bg);cursor:pointer}
button.ghost{background:transparent;color:var(--loss);border-color:var(--line)}
ul.msgs{margin:0;padding-left:20px;font-size:13.5px}
.warn h2{color:var(--warn)} .err h2{color:var(--loss)}
code{font-size:12.5px}
"""


def page(body: str) -> bytes:
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>cryptop - UK crypto tax</title><style>{CSS}</style></head><body>
<header><h1>cryptop</h1><span>UK crypto CGT &middot; v{e(__version__)} &middot; not tax advice</span></header>
<main>{body}</main></body></html>""".encode()


def gl(v) -> str:
    cls = "gain" if v > 0 else "loss" if v < 0 else ""
    return f'<td class="n {cls}">{e(money(v))}</td>'


def storage_problem() -> str | None:
    """Explain why the data directory is unusable, or None if it is fine."""
    d = data_dir()
    try:
        imports_dir()
        probe = imports_dir() / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return None
    except OSError as exc:
        return (f"Cannot write to {d}: {exc.strerror or exc}. The container runs as "
                f"uid {os.getuid()} gid {os.getgid()} - give that user write access to the "
                "dataset mounted at /data (TrueNAS: Datasets > Permissions > owner 'apps'), "
                "then restart the stack.")


def render(year: int | None) -> bytes:
    problem = storage_problem()
    if problem:
        return page(f"<section class='err'><h2>Storage problem</h2><p>{e(problem)}</p></section>")
    files, r, errors, warnings, rules = compute()
    out = []

    rows = "".join(
        f"<tr><td>{e(p.name)}</td><td class='n'>{p.stat().st_size / 1024:,.0f} KB</td>"
        f"<td><form class='inline' method='post' action='/delete?name={quote(p.name)}' "
        f"onsubmit=\"return confirm('Delete {e(p.name)}?')\">"
        f"<button class='ghost'>Delete</button></form></td></tr>"
        for p in files) or "<tr><td colspan=3 class='muted'>No files yet.</td></tr>"
    out.append(f"""<section><h2>Imports</h2>
<table><tr><th>File</th><th class='n'>Size</th><th></th></tr>{rows}</table>
<form method="post" action="/upload" enctype="multipart/form-data" style="margin-top:14px">
<input type="file" name="file" accept=".csv" multiple required> <button>Upload CSV</button>
<span class="muted">&nbsp;Koinly export (GBP base currency) or cryptop generic CSV</span></form>
</section>""")

    if errors:
        out.append("<section class='err'><h2>Errors &ndash; these rows were not counted "
                   f"({len(errors)})</h2><ul class='msgs'>"
                   + "".join(f"<li>{e(m)}</li>" for m in errors[:200]) + "</ul></section>")

    if r.years:
        y = year if year in r.years else max(r.years)
        tabs = "".join(
            f"<a class='{'on' if k == y else ''}' href='/?year={k}'>{e(taxyear.label(k))}</a>"
            for k in r.years)
        ys = r.years[y]
        aea = ys.exempt_amount
        stats = [
            ("Disposals", f"{len(ys.disposals)}"),
            ("Proceeds", money(ys.proceeds)),
            ("Allowable costs", money(ys.costs)),
            ("Gains", money(ys.gains)),
            ("Losses", money(ys.losses)),
            ("Net gain / loss", money(ys.net)),
        ]
        if aea is not None:
            stats.append(("Annual exempt amount", money(aea)))
        split = ys.net_split_2024()
        if split:
            stats += [("Net before 30 Oct 2024", money(split[0])),
                      ("Net from 30 Oct 2024", money(split[1]))]
        if ys.income:
            stats.append(("Crypto income", money(ys.income_total)))
        cards = "".join(f"<div class='stat'><small>{e(k)}</small><b>{e(v)}</b></div>"
                        for k, v in stats)

        disp_rows = []
        for d in ys.disposals:
            matched_by = "<br>".join(
                e(f"{m.rule} {m.qty}" + (f" (acq {m.acquired_on})" if m.acquired_on else ""))
                for m in d.matches)
            disp_rows.append(
                f"<tr><td>{d.day}</td><td>{e(d.asset)}</td><td class='n'>{e(str(d.qty))}</td>"
                f"<td class='n'>{e(money(d.proceeds))}</td>"
                f"<td class='n'>{e(money(d.cost + d.fees))}</td>{gl(d.gain)}"
                f"<td class='muted'><code>{matched_by}</code></td></tr>")
        out.append(f"""<section><div class="tabs">{tabs}</div>
<h2>Tax year {e(ys.label)} <span class="muted">(6 Apr {y} &ndash; 5 Apr {y + 1})</span></h2>
<div class="stats">{cards}</div></section>
<section><h2>Disposals <a class="muted" style="font-weight:400;font-size:13px"
href="/disposals.csv?year={y}">download CSV</a></h2>
<table><tr><th>Date</th><th>Asset</th><th class='n'>Quantity</th><th class='n'>Proceeds</th>
<th class='n'>Cost incl. fees</th><th class='n'>Gain</th><th>Matched by</th></tr>
{''.join(disp_rows) or "<tr><td colspan=7 class='muted'>No disposals this year.</td></tr>"}
</table></section>""")

        if ys.income:
            inc = "".join(
                f"<tr><td>{i.day}</td><td>{e(i.asset)}</td><td class='n'>{e(str(i.qty))}</td>"
                f"<td class='n'>{e(money(i.gbp))}</td><td>{e(i.label)}</td></tr>"
                for i in sorted(ys.income, key=lambda i: i.day))
            out.append(f"""<section><h2>Income (miscellaneous income, not CGT)</h2>
<table><tr><th>Date</th><th>Asset</th><th class='n'>Quantity</th><th class='n'>Value</th>
<th>Label</th></tr>{inc}</table></section>""")

    if r.pools or r.assets:
        pools = "".join(
            f"<tr><td><a href='/asset?name={quote(a)}'>{e(a)}</a></td>"
            f"<td class='n'>{e(str(p.qty))}</td>"
            f"<td class='n'>{e(money(p.cost))}</td></tr>"
            for a, p in sorted(r.pools.items()))
        links = " ".join(f"<a href='/asset?name={quote(a)}'>{e(a)}</a>" for a in r.assets)
        out.append(f"""<section><h2>Section 104 pools (current holdings)</h2>
<table><tr><th>Asset</th><th class='n'>Quantity</th><th class='n'>Pooled cost</th></tr>
{pools}</table>
<p class="muted" style="margin-top:12px">Ledger with running balance (find where a coin goes
negative): {links}</p></section>""")

    if rules is not None:
        rr = "".join(
            f"<tr><td>{e(rule.direction)}</td><td><code>{e(rule.match)}</code></td>"
            f"<td>{e(rule.asset or 'any')}</td>"
            f"<td>{e(rules_mod.ACTIONS[rule.direction][rule.action])}</td>"
            f"<td class='n'>{r.rule_hits.get(i, 0):,}</td>"
            f"<td><form class='inline' method='post' action='/rules/delete'>"
            f"<input type='hidden' name='index' value='{i}'>"
            f"<button class='ghost'>Remove</button></form></td></tr>"
            for i, rule in enumerate(rules))
        out.append(f"""<section><h2>Classification rules</h2>
<p class="muted">Applied to deposits/withdrawals that Koinly left unlabelled and that were not
matched as transfers. A rule matches when the description contains the text; the first
matching rule wins. Rows already tagged in Koinly (e.g. <code>reward</code>) are not affected.
<a href="/rules/edit">Edit all rules as text</a></p>
<table><tr><th>Applies to</th><th>Description contains</th><th>Coin</th><th>Treated as</th>
<th class='n'>Rows</th><th></th></tr>{rr or "<tr><td colspan=6 class='muted'>No rules.</td></tr>"}
</table></section>""")

    if r.movements:
        mv = "".join(
            f"<tr><td>{e(g.type)}</td><td>{e(g.asset)}</td><td>{e(g.description)}</td>"
            f"<td class='n'>{g.count:,}</td><td class='n'>{e(str(g.qty.normalize()))}</td>"
            f"<td class='n'>{e(money(g.gbp))}</td><td>{g.first} &ndash; {g.last}</td>"
            f"<td class='muted'><code>{e(', '.join(g.rows))}</code></td>"
            f"<td>{rule_form(g.type, g.description, g.asset)}</td></tr>"
            for g in r.movements)
        n = sum(g.count for g in r.movements)
        out.append(f"""<section class='warn'><h2>Unclassified deposits &amp; withdrawals
({n:,} rows in {len(r.movements)} groups)</h2>
<p class="muted">These are left out of the calculation. An ignored <b>deposit</b> means those
coins have no cost, so selling them later counts in full as gain (overstates tax). An ignored
<b>withdrawal</b> keeps the coins in your pool, so if they were really sold, spent or gifted
elsewhere, that disposal is missing. {r.paired:,} withdrawal/deposit pairs were matched
automatically as transfers between your own wallets.</p>
<table><tr><th>Type</th><th>Asset</th><th>Description</th><th class='n'>Rows</th>
<th class='n'>Quantity</th><th class='n'>Value</th><th>Dates</th><th>Example rows</th>
<th>Treat as</th></tr>
{mv}</table></section>""")

    if warnings:
        out.append(f"<section class='warn'><h2>Warnings ({len(warnings)})</h2><ul class='msgs'>"
                   + "".join(f"<li>{e(m)}</li>" for m in warnings[:300])
                   + (f"<li>... and {len(warnings) - 300} more</li>" if len(warnings) > 300 else "")
                   + "</ul></section>")

    return page("".join(out))


def render_asset(asset: str) -> bytes:
    _, r, _, _, _ = compute()
    lines = rpt.ledger(r, asset)
    rows = []
    first_negative = True
    for ln in lines:
        ignored = ln.kind.startswith("ignored")
        neg = ln.balance < 0 and not ignored
        anchor = ""
        if neg and first_negative:
            anchor, first_negative = " id='first-negative'", False
        rows.append(
            f"<tr{anchor} class='{'muted' if ignored else ''}'><td>{ln.day}</td><td>{e(ln.kind)}</td>"
            f"<td class='n {'gain' if ln.qty > 0 else 'loss'}'>{e(str(ln.qty))}</td>"
            f"<td class='n'>{e(money(ln.gbp)) if ln.gbp is not None else ''}</td>"
            f"<td class='n {'loss' if neg else ''}'>{e(str(ln.balance))}</td>"
            f"<td>{e(ln.note)}</td><td class='muted'><code>{e(ln.source)}</code></td></tr>")
    jump = ("<p><a href='#first-negative'>Jump to where the balance first goes negative</a></p>"
            if not first_negative else "<p class='muted'>Balance never goes negative.</p>")
    return page(f"""<section><p><a href="/">&larr; Back</a></p>
<h2>{e(asset)} ledger ({len(lines):,} lines)</h2>
<p class="muted">Every acquisition and disposal of {e(asset)} that cryptop used, plus ignored
(unclassified) deposits/withdrawals in grey, which do not change the balance. Pairs matched as
own-wallet transfers are not shown. A negative balance means more was disposed of than
cryptop knows you acquired.</p>{jump}
<table><tr><th>Date</th><th>Kind</th><th class='n'>Quantity</th><th class='n'>GBP</th>
<th class='n'>Balance</th><th>Note</th><th>Row</th></tr>{''.join(rows)}</table></section>""")


def render_rules_editor(text: str | None = None, error: str | None = None) -> bytes:
    if text is None:
        try:
            text = rules_mod.to_json(load_rules())
        except (ValueError, KeyError) as exc:
            text, error = rules_path().read_text(), str(exc)
    actions = "".join(
        f"<tr><td>{e(d)}</td><td><code>{e(k)}</code></td><td>{e(v)}</td></tr>"
        for d, acts in rules_mod.ACTIONS.items() for k, v in acts.items())
    err = f"<p class='loss'><b>Not saved:</b> {e(error)}</p>" if error else ""
    return page(f"""<section><p><a href="/">&larr; Back</a></p><h2>Edit rules</h2>{err}
<p class="muted">A JSON list. Each rule: <code>direction</code> (deposit / withdrawal),
<code>match</code> (text the cleaned description contains, case-insensitive; numbers show as
<code>#</code>), <code>action</code>, and optional <code>asset</code> (only that coin; required
when match is <code>(no description)</code>). The first matching rule wins.</p>
<form method="post" action="/rules/edit">
<textarea name="rules" rows="28" style="width:100%;font:13px ui-monospace,monospace">{e(text)}</textarea>
<p><button>Save rules</button></p></form>
<table><tr><th>Direction</th><th>Action</th><th>Meaning</th></tr>{actions}</table></section>""")


def rule_form(direction: str, description: str, asset: str = "") -> str:
    if direction not in rules_mod.ACTIONS:
        return ""
    # Rows with no description can only be matched per coin.
    asset_field = (f"<input type='hidden' name='asset' value='{e(asset)}'>"
                   if description == rules_mod.NO_DESCRIPTION else "")
    opts = "".join(f"<option value='{k}'>{e(v.split(' - ')[0])}</option>"
                   for k, v in rules_mod.ACTIONS[direction].items())
    return (f"<form class='inline' method='post' action='/rules'>{asset_field}"
            f"<input type='hidden' name='direction' value='{e(direction)}'>"
            f"<input type='hidden' name='match' value='{e(description)}'>"
            f"<select name='action'>{opts}</select> <button>Apply</button></form>")


def disposals_csv(year: int) -> bytes:
    _, r, _, _, _ = compute()
    ys = r.years.get(year)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "asset", "quantity", "proceeds_gbp", "fees_gbp", "cost_gbp",
                "gain_gbp", "matching"])
    for d in (ys.disposals if ys else []):
        rules = "; ".join(f"{m.rule} {m.qty}" + (f" (acq {m.acquired_on})" if m.acquired_on else "")
                          for m in d.matches)
        w.writerow([d.day.isoformat(), d.asset, d.qty, f"{d.proceeds:.2f}", f"{d.fees:.2f}",
                    f"{d.cost:.2f}", f"{d.gain:.2f}", rules])
    return buf.getvalue().encode()


def parse_uploads(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    msg = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    files = []
    if not msg.is_multipart():
        return files
    for part in msg.iter_parts():
        name = part.get_filename()
        if name:
            files.append((name, part.get_payload(decode=True) or b""))
    return files


def safe_name(name: str) -> str | None:
    name = SAFE_NAME.sub("_", Path(name.replace("\\", "/")).name).strip("._")
    if not name.lower().endswith(".csv"):
        return None
    return name


class Handler(BaseHTTPRequestHandler):
    server_version = "cryptop"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _authed(self) -> bool:
        pw = os.environ.get("CRYPTOP_PASSWORD")
        if not pw:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, given = base64.b64decode(h[6:]).decode().partition(":")
                if hmac.compare_digest(given, pw):
                    return True
            except Exception:
                pass
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="cryptop"')
        self.end_headers()
        return False

    def _send(self, body: bytes, ctype="text/html; charset=utf-8", status=200, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; form-action 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to="/"):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", to)
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/healthz":
            return self._send(b"ok", "text/plain")
        if not self._authed():
            return
        q = parse_qs(url.query)
        year = int(q["year"][0]) if q.get("year", [""])[0].isdigit() else None
        if url.path == "/":
            return self._send(render(year))
        if url.path == "/rules/edit":
            return self._send(render_rules_editor())
        if url.path == "/asset" and q.get("name"):
            return self._send(render_asset(q["name"][0].upper()))
        if url.path == "/disposals.csv" and year:
            return self._send(disposals_csv(year), "text/csv; charset=utf-8", extra={
                "Content-Disposition":
                    f'attachment; filename="disposals-{taxyear.label(year).replace("/", "-")}.csv"'})
        self._send(b"not found", "text/plain", 404)

    def do_POST(self):
        if not self._authed():
            return
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            return self._send(b"upload too large", "text/plain", 413)
        body = self.rfile.read(length)
        if url.path == "/upload":
            if storage_problem():
                return self._redirect("/")
            saved = 0
            for name, data in parse_uploads(self.headers.get("Content-Type", ""), body):
                safe = safe_name(name)
                if safe:
                    (imports_dir() / safe).write_bytes(data)
                    saved += 1
            if not saved:
                return self._send(page("<section><h2>Nothing uploaded</h2><p>Only .csv files "
                                       "are accepted. <a href='/'>Back</a></p></section>"), status=400)
            return self._redirect("/")
        if url.path == "/rules":
            form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
            try:
                rule = rules_mod.validate(form.get("direction", ""), form.get("match", ""),
                                          form.get("action", ""), form.get("asset", ""))
            except ValueError as exc:
                return self._send(page(f"<section class='err'><h2>Rule not saved</h2>"
                                       f"<p>{e(str(exc))}</p><a href='/'>Back</a></section>"), status=400)
            rules = [x for x in load_rules()
                     if (x.direction, x.match, x.asset) != (rule.direction, rule.match, rule.asset)]
            rules_mod.save(rules_path(), rules + [rule])
            return self._redirect("/")
        if url.path == "/rules/edit":
            form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace"),
                                                 keep_blank_values=True).items()}
            text = form.get("rules", "")
            try:
                rules = rules_mod.from_json(text)
            except ValueError as exc:  # includes JSON syntax errors
                return self._send(render_rules_editor(text, str(exc)), status=400)
            rules_mod.save(rules_path(), rules)
            return self._redirect("/")
        if url.path == "/rules/delete":
            form = {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}
            rules = load_rules()
            idx = form.get("index", "")
            if idx.isdigit() and int(idx) < len(rules):
                del rules[int(idx)]
                rules_mod.save(rules_path(), rules)
            return self._redirect("/")
        if url.path == "/delete":
            name = parse_qs(url.query).get("name", [""])[0]
            target = imports_dir() / (safe_name(name) or "")
            if safe_name(name) and target.is_file() and target.parent == imports_dir():
                target.unlink()
            return self._redirect("/")
        self._send(b"not found", "text/plain", 404)


def serve(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = port or int(os.environ.get("CRYPTOP_PORT", "8080"))
    problem = storage_problem()
    if problem:
        print(f"WARNING: {problem}", flush=True)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"cryptop {__version__} listening on http://{host}:{port} (data: {data_dir()})",
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
