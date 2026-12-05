"""HTML rendering for the web UI: layout, components and pages (no dependencies)."""
from __future__ import annotations

import html
import math
import os
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

from . import __version__
from . import reconcile as rec
from . import report as rpt
from . import rules as rules_mod
from .uk import taxyear

e = html.escape


# ---------------------------------------------------------------- formatting

def money(v: Decimal | None) -> str:
    if v is None:
        return ""
    q = v.quantize(Decimal("0.01"), ROUND_HALF_UP)
    return f"{'-' if q < 0 else ''}£{abs(q):,}"


def money0(v: Decimal) -> str:
    q = v.quantize(Decimal("1"), ROUND_HALF_UP)
    return f"{'-' if q < 0 else ''}£{abs(q):,}"


def qty(v: Decimal | None) -> str:
    """Plain decimal with thousands separators, no exponent, no trailing zeros."""
    if v is None:
        return ""
    s = format(v.normalize(), "f")
    neg = s.startswith("-")
    s = s.lstrip("-")
    whole, _, frac = s.partition(".")
    whole = f"{int(whole):,}"
    return ("-" if neg else "") + whole + (f".{frac}" if frac else "")


def signed_cls(v: Decimal) -> str:
    return "pos" if v > 0 else "neg" if v < 0 else ""


# ---------------------------------------------------------------- styles

CSS = """
:root{color-scheme:light;
--bg:#f5f5f3;--surface:#ffffff;--surface-2:#f9f9f7;--fg:#191919;--muted:#666666;--faint:#8a8a85;
--line:#e5e5e0;--line-strong:#d4d4ce;--accent:#2370cd;--accent-weak:#eaf2fd;
--pos:#1b64be;--neg:#c2393a;--bar-pos:#257de0;--bar-neg:#ec4647;--grid:#ececea;
--warn-bg:#fff7e6;--warn-line:#f2d59a;--warn-fg:#7a5200;
--err-bg:#fdeeee;--err-line:#f3c2c2;--err-fg:#a32b2c;--ok-fg:#0b7a22;
--shadow:0 1px 2px rgba(0,0,0,.04),0 1px 1px rgba(0,0,0,.03)}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;
--bg:#111111;--surface:#191919;--surface-2:#1f1f1f;--fg:#efefef;--muted:#9c9c9c;--faint:#7c7c7c;
--line:#2c2c2c;--line-strong:#3a3a3a;--accent:#6aabf1;--accent-weak:#16283d;
--pos:#6aabf1;--neg:#f07a7b;--bar-pos:#338ced;--bar-neg:#eb6263;--grid:#262626;
--warn-bg:#2a2210;--warn-line:#5a4618;--warn-fg:#f0c66a;
--err-bg:#2c1617;--err-line:#5c2a2b;--err-fg:#f49a9a;--ok-fg:#4fd165;--shadow:none}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;font:14.5px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
background:var(--bg);color:var(--fg)}
a{color:var(--accent);text-decoration:none} a:hover{text-decoration:underline}
code,.mono{font:12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}

.top{position:sticky;top:0;z-index:10;background:var(--surface);border-bottom:1px solid var(--line)}
.top-in{max-width:1180px;margin:0 auto;padding:0 28px;display:flex;align-items:center;gap:28px;height:56px}
.brand{font-weight:700;font-size:16px;letter-spacing:-.01em;color:var(--fg);display:flex;align-items:center;gap:8px}
.brand i{width:10px;height:10px;border-radius:3px;background:var(--bar-pos);display:inline-block}
nav{display:flex;gap:2px;flex:1;overflow-x:auto}
nav a{color:var(--muted);padding:7px 11px;border-radius:7px;font-weight:500;white-space:nowrap;
display:flex;align-items:center;gap:6px}
nav a:hover{background:var(--surface-2);color:var(--fg);text-decoration:none}
nav a.on{color:var(--fg);background:var(--accent-weak)}
.badge{font-size:11.5px;font-weight:600;padding:1px 7px;border-radius:999px;background:var(--warn-bg);
color:var(--warn-fg);border:1px solid var(--warn-line)}
.badge.err{background:var(--err-bg);color:var(--err-fg);border-color:var(--err-line)}
.top small{color:var(--faint);white-space:nowrap}

main{max-width:1180px;margin:0 auto;padding:28px 28px 80px}
.head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:18px;flex-wrap:wrap}
h1{font-size:22px;letter-spacing:-.015em;margin:0}
.head p{margin:4px 0 0;color:var(--muted)}
h2{font-size:15px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 14px;font-size:13.5px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:20px 22px;
margin-bottom:18px;box-shadow:var(--shadow)}
.card.flush{padding:0;overflow:hidden}
.card.flush>.card-h{padding:18px 22px 6px}
.muted{color:var(--muted)}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}

.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:18px}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:14px 16px;box-shadow:var(--shadow)}
.kpi span{display:block;color:var(--muted);font-size:12.5px;font-weight:500}
.kpi b{display:block;font-size:21px;font-weight:650;letter-spacing:-.015em;margin-top:2px;
font-variant-numeric:tabular-nums}
.kpi small{color:var(--faint);font-size:12px}
.pos{color:var(--pos)} .neg{color:var(--neg)}

.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
thead th{background:var(--surface-2);color:var(--muted);font-weight:600;
font-size:12px;text-transform:uppercase;letter-spacing:.04em}
tbody tr:hover td{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:0}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.d{white-space:nowrap;font-variant-numeric:tabular-nums}
tr.dim td{color:var(--faint)}
tr.flag td{background:var(--err-bg)}
tfoot td{font-weight:650;border-top:1px solid var(--line-strong);border-bottom:0}

.tag{display:inline-block;font-size:11.5px;font-weight:600;padding:1px 7px;border-radius:5px;
border:1px solid var(--line-strong);color:var(--muted);white-space:nowrap;margin:1px 2px 1px 0}
.tag.sd{color:var(--accent);border-color:var(--accent)}
.tag.bb{color:var(--warn-fg);border-color:var(--warn-line);background:var(--warn-bg)}
.tag.un{color:var(--err-fg);border-color:var(--err-line);background:var(--err-bg)}

.pills{display:flex;gap:6px;flex-wrap:wrap}
.pills a{padding:5px 12px;border:1px solid var(--line);border-radius:999px;color:var(--fg);
background:var(--surface);font-weight:500;font-variant-numeric:tabular-nums}
.pills a:hover{text-decoration:none;border-color:var(--line-strong)}
.pills a.on{background:var(--fg);color:var(--surface);border-color:var(--fg)}

button,.btn{font:inherit;font-weight:550;font-size:13.5px;padding:7px 14px;border-radius:8px;
border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer;display:inline-block}
button:hover,.btn:hover{filter:brightness(1.07);text-decoration:none}
.btn.ghost,button.ghost{background:transparent;color:var(--fg);border-color:var(--line-strong)}
button.danger{background:transparent;color:var(--neg);border-color:var(--line-strong);padding:4px 10px;font-size:12.5px}
select,input[type=search],textarea{font:inherit;font-size:13.5px;padding:6px 9px;border-radius:8px;
border:1px solid var(--line-strong);background:var(--surface);color:var(--fg)}
input[type=search]{min-width:240px}
form.inline{display:inline-flex;gap:6px;align-items:center;margin:0}

.notice{border:1px solid var(--warn-line);background:var(--warn-bg);color:var(--warn-fg);
border-radius:10px;padding:12px 16px;margin-bottom:18px}
.notice.err{border-color:var(--err-line);background:var(--err-bg);color:var(--err-fg)}
.notice.ok{border-color:var(--line);background:var(--surface);color:var(--ok-fg)}
.notice a{color:inherit;text-decoration:underline}
ul.msgs{margin:0;padding-left:18px} ul.msgs li{margin:3px 0}

.drop{display:block;border:1.5px dashed var(--line-strong);border-radius:12px;padding:28px;text-align:center;
color:var(--muted);cursor:pointer;background:var(--surface-2)}
.drop:hover,.drop.over{border-color:var(--accent);color:var(--fg)}
.drop b{color:var(--fg)}
.drop input{display:none}

details summary{cursor:pointer;color:var(--muted);list-style:none}
details summary::-webkit-details-marker{display:none}
details summary:hover{color:var(--fg)}

.chart{position:relative}
.chart svg{display:block;width:100%;height:auto;overflow:visible}
.chart .gl{stroke:var(--grid);stroke-width:1}
.chart .base{stroke:var(--line-strong);stroke-width:1}
.chart .ax{fill:var(--muted);font-size:11.5px;font-variant-numeric:tabular-nums}
.chart .lbl{fill:var(--fg);font-size:11.5px;font-weight:600;font-variant-numeric:tabular-nums}
.chart .bp{fill:var(--bar-pos)} .chart .bn{fill:var(--bar-neg)}
.chart .hit{fill:transparent;cursor:default}
.chart g.bar:hover .bp,.chart g.bar:focus .bp,.chart g.bar:hover .bn,.chart g.bar:focus .bn{opacity:.82}
.chart g.bar:focus{outline:none}
.tip{position:absolute;pointer-events:none;background:var(--fg);color:var(--surface);font-size:12.5px;
padding:8px 10px;border-radius:8px;white-space:nowrap;transform:translate(-50%,-100%);margin-top:-8px;
opacity:0;transition:opacity .08s;line-height:1.45;font-variant-numeric:tabular-nums}
.tip b{font-weight:650}
.foot{color:var(--faint);font-size:12px;margin-top:28px}
@media (max-width:720px){.top-in,main{padding-left:16px;padding-right:16px}.top small{display:none}
input[type=search]{min-width:0;width:100%}}
"""

JS = """
document.querySelectorAll('[data-filter]').forEach(function(inp){
  var t=document.getElementById(inp.dataset.filter);
  inp.addEventListener('input',function(){var q=inp.value.toLowerCase();
    t.querySelectorAll('tbody tr').forEach(function(tr){
      tr.style.display=tr.textContent.toLowerCase().indexOf(q)<0?'none':'';});});});
document.querySelectorAll('.chart').forEach(function(c){
  var tip=c.querySelector('.tip');
  function show(g){var r=c.getBoundingClientRect(),b=g.querySelector('.hit').getBoundingClientRect();
    tip.innerHTML=g.dataset.tip;tip.style.left=(b.left-r.left+b.width/2)+'px';
    tip.style.top=(Math.max(b.top-r.top,24))+'px';tip.style.opacity=1;}
  c.querySelectorAll('g.bar').forEach(function(g){
    g.addEventListener('mouseenter',function(){show(g)});
    g.addEventListener('focus',function(){show(g)});
    g.addEventListener('mouseleave',function(){tip.style.opacity=0});
    g.addEventListener('blur',function(){tip.style.opacity=0});});});
document.querySelectorAll('.drop').forEach(function(d){
  var inp=d.querySelector('input'),f=d.closest('form');
  inp.addEventListener('change',function(){if(inp.files.length)f.submit();});
  ['dragenter','dragover'].forEach(function(ev){d.addEventListener(ev,function(x){x.preventDefault();d.classList.add('over');});});
  ['dragleave','drop'].forEach(function(ev){d.addEventListener(ev,function(x){x.preventDefault();d.classList.remove('over');});});
  d.addEventListener('drop',function(x){inp.files=x.dataTransfer.files;if(inp.files.length)f.submit();});});
"""

NAV = [("/", "Overview"), ("/year", "Tax years"), ("/holdings", "Holdings"),
       ("/review", "Review"), ("/rules", "Rules"), ("/compare", "Compare"),
       ("/imports", "Imports")]


def layout(title: str, active: str, body: str, review_count: int = 0,
           review_err: bool = False) -> bytes:
    links = []
    for href, label in NAV:
        badge = ""
        if href == "/review" and review_count:
            badge = f"<span class='badge{' err' if review_err else ''}'>{review_count:,}</span>"
        links.append(f"<a href='{href}' class='{'on' if href == active else ''}'>"
                     f"{label}{badge}</a>")
    logout = ("<a class='btn ghost' style='padding:4px 10px' href='/logout'>Log out</a>"
              if os.environ.get("CRYPTOP_PASSWORD") else "")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · cryptop</title><style>{CSS}</style></head><body>
<header class="top"><div class="top-in"><a class="brand" href="/"><i></i>cryptop</a>
<nav>{''.join(links)}</nav><small>UK CGT · v{e(__version__)}</small>{logout}</div></header>
<main>{body}
<p class="foot">cryptop applies HMRC's same-day, bed-and-breakfast and Section 104 rules to the
data you import. It is not tax advice - check the figures before filing.</p></main>
<script>{JS}</script></body></html>""".encode()


def head(title: str, sub: str = "", right: str = "") -> str:
    return (f"<div class='head'><div><h1>{e(title)}</h1>"
            + (f"<p>{sub}</p>" if sub else "") + f"</div><div class='row'>{right}</div></div>")


def kpi(label: str, value: str, sub: str = "", cls: str = "") -> str:
    return (f"<div class='kpi'><span>{e(label)}</span><b class='{cls}'>{e(value)}</b>"
            + (f"<small>{sub}</small>" if sub else "") + "</div>")


def table(cols: list[tuple[str, str]], rows: list[str], tid: str = "", foot: str = "",
          empty: str = "Nothing here.") -> str:
    th = "".join(f"<th class='{c}'>{e(h)}</th>" for h, c in cols)
    body = "".join(rows) or f"<tr><td colspan='{len(cols)}' class='muted'>{e(empty)}</td></tr>"
    return (f"<div class='tw'><table{f' id={tid!r}' if tid else ''}><thead><tr>{th}</tr></thead>"
            f"<tbody>{body}</tbody>{f'<tfoot>{foot}</tfoot>' if foot else ''}</table></div>")


def notices(errors: list[str], limit: int = 0) -> str:
    if not errors:
        return ""
    shown = errors[:limit] if limit else errors
    more = f"<li>… and {len(errors) - len(shown):,} more</li>" if len(errors) > len(shown) else ""
    return (f"<div class='notice err'><b>{len(errors):,} row(s) could not be used</b>"
            f"<ul class='msgs'>{''.join(f'<li>{e(m)}</li>' for m in shown)}{more}</ul></div>")


# ---------------------------------------------------------------- chart

def _nice_step(span: float, target: int = 4) -> float:
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _bar_path(x: float, w: float, y0: float, y1: float, r: float = 4) -> str:
    """Bar from baseline y0 to data end y1, rounded only at the data end."""
    h = abs(y1 - y0)
    r = min(r, h, w / 2)
    if y1 < y0:  # grows upward
        return (f"M{x:.1f},{y0:.1f}V{y1 + r:.1f}Q{x:.1f},{y1:.1f} {x + r:.1f},{y1:.1f}"
                f"H{x + w - r:.1f}Q{x + w:.1f},{y1:.1f} {x + w:.1f},{y1 + r:.1f}V{y0:.1f}Z")
    return (f"M{x:.1f},{y0:.1f}V{y1 - r:.1f}Q{x:.1f},{y1:.1f} {x + r:.1f},{y1:.1f}"
            f"H{x + w - r:.1f}Q{x + w:.1f},{y1:.1f} {x + w:.1f},{y1 - r:.1f}V{y0:.1f}Z")


def gains_chart(years: list[rpt.YearSummary]) -> str:
    """Net gain per tax year: one series, polarity shown by position and colour."""
    if not years:
        return ""
    vals = [float(y.net) for y in years]
    lo, hi = min(0.0, *vals), max(0.0, *vals)
    if hi == lo:
        hi = lo + 1
    step = _nice_step(hi - lo)
    lo_t = math.floor(lo / step) * step
    hi_t = math.ceil(hi / step) * step
    W, H, L, R, T, B = 760, 260, 64, 8, 24, 30
    pw, ph = W - L - R, H - T - B

    def Y(v):
        return T + (hi_t - v) / (hi_t - lo_t) * ph

    n = len(years)
    band = pw / n
    bw = min(56, band * 0.56)
    parts = []
    t = lo_t
    while t <= hi_t + step / 2:
        y = Y(t)
        parts.append(f"<line class='gl' x1='{L}' x2='{W - R}' y1='{y:.1f}' y2='{y:.1f}'/>"
                     f"<text class='ax' x='{L - 8}' y='{y + 4:.1f}' text-anchor='end'>"
                     f"{e(money0(Decimal(str(t))))}</text>")
        t += step
    y0 = Y(0)
    for i, ys in enumerate(years):
        v = float(ys.net)
        cx = L + band * i + band / 2
        x = cx - bw / 2
        y1 = Y(v)
        cls = "bp" if v >= 0 else "bn"
        bar = _bar_path(x, bw, y0, y1) if abs(y1 - y0) >= 1 else ""
        lab_y = y1 - 7 if v >= 0 else y1 + 15
        tip = (f"<b>{e(ys.label)}</b><br>Net {e(money(ys.net))}<br>Gains {e(money(ys.gains))}"
               f" · Losses {e(money(ys.losses))}<br>{len(ys.disposals):,} disposals")
        parts.append(
            f"<g class='bar' tabindex='0' data-tip='{e(tip)}' "
            f"aria-label='{e(ys.label)}: net {e(money(ys.net))}'>"
            f"<rect class='hit' x='{L + band * i:.1f}' y='{T}' width='{band:.1f}' height='{ph}'/>"
            + (f"<path class='{cls}' d='{bar}'/>" if bar else "")
            + f"<text class='lbl' x='{cx:.1f}' y='{lab_y:.1f}' text-anchor='middle'>"
            f"{e(money0(ys.net))}</text>"
            f"<text class='ax' x='{cx:.1f}' y='{H - 8}' text-anchor='middle'>{e(ys.label)}</text>"
            "</g>")
    parts.append(f"<line class='base' x1='{L}' x2='{W - R}' y1='{y0:.1f}' y2='{y0:.1f}'/>")
    return (f"<div class='chart'><svg viewBox='0 0 {W} {H}' role='img' "
            f"aria-label='Net capital gain by tax year'>{''.join(parts)}</svg>"
            f"<div class='tip'></div></div>")


# ---------------------------------------------------------------- pages

class Ctx:
    """Everything a page needs, computed once per request."""

    def __init__(self, files, report: rpt.Report, errors, warnings, rules):
        self.files, self.r, self.errors, self.warnings, self.rules = (
            files, report, errors, warnings, rules)
        self.unclassified = sum(g.count for g in report.movements)

    @property
    def review_count(self) -> int:
        return self.unclassified + len(self.errors)

    def page(self, title: str, active: str, body: str) -> bytes:
        return layout(title, active, body, self.review_count, bool(self.errors))


def overview(c: Ctx) -> bytes:
    r = c.r
    if not c.files:
        return c.page("Overview", "/", head("Welcome to cryptop") + f"""
<div class="card"><h2>Start by importing your data</h2>
<p class="sub">Upload a Koinly transaction export (GBP base currency) or a cryptop generic CSV.
cryptop recalculates everything from your files each time, applying UK matching rules.</p>
<a class="btn" href="/imports">Import a CSV</a></div>""")
    years = list(r.years.values())
    total_net = sum((y.net for y in years), Decimal(0))
    total_income = sum((y.income_total for y in years), Decimal(0))
    held_cost = sum((p.cost for p in r.pools.values()), Decimal(0))
    attention = ""
    if c.review_count:
        bits = []
        if c.errors:
            bits.append(f"{len(c.errors):,} row(s) could not be used")
        if c.unclassified:
            bits.append(f"{c.unclassified:,} deposits/withdrawals are unclassified")
        attention = (f"<div class='notice{' err' if c.errors else ''}'>{'; '.join(bits)}. "
                     f"<a href='/review'>Review them</a> - until then the figures are incomplete."
                     "</div>")
    kp = (kpi("Net gains, all years", money(total_net), f"{len(years)} tax years",
              signed_cls(total_net))
          + kpi("Crypto income, all years", money(total_income), "miscellaneous income")
          + kpi("Holdings at cost", money(held_cost), f"{len(r.pools)} coins in pools")
          + kpi("Needs review", f"{c.review_count:,}", "rows", "neg" if c.review_count else ""))
    rows = []
    for y in reversed(years):
        aea = y.exempt_amount
        above = max(Decimal(0), y.net - aea) if aea is not None else None
        rows.append(
            f"<tr><td><a href='/year?y={y.year}'>{e(y.label)}</a></td>"
            f"<td class='n'>{len(y.disposals):,}</td><td class='n'>{money(y.proceeds)}</td>"
            f"<td class='n'>{money(y.costs)}</td>"
            f"<td class='n {signed_cls(y.net)}'>{money(y.net)}</td>"
            f"<td class='n'>{money(aea) if aea is not None else '–'}</td>"
            f"<td class='n'>{money(above) if above is not None else '–'}</td>"
            f"<td class='n'>{money(y.income_total) if y.income else '–'}</td></tr>")
    tbl = table([("Tax year", ""), ("Disposals", "n"), ("Proceeds", "n"), ("Costs", "n"),
                 ("Net gain", "n"), ("Exempt amount", "n"), ("Above exempt", "n"),
                 ("Income", "n")], rows)
    body = (head("Overview", "Capital gains and income across all imported tax years.")
            + attention + f"<div class='kpis'>{kp}</div>"
            + f"""<div class="card"><h2>Net capital gain by tax year</h2>
<p class="sub">Gains minus losses for each year (6 April – 5 April). Hover a bar for detail.</p>
{gains_chart(years)}</div>
<div class="card flush"><div class="card-h"><h2>All tax years</h2>
<p class="sub">"Above exempt" is net gain less the annual exempt amount, before any losses
brought forward from earlier years.</p></div>{tbl}</div>""")
    return c.page("Overview", "/", body)


def _match_tags(d) -> str:
    out = []
    for m in d.matches:
        cls, name = {"same-day": ("sd", "same day"), "bed-and-breakfast": ("bb", "30-day"),
                     "s104": ("", "pool"), "unmatched": ("un", "no cost")}.get(m.rule, ("", m.rule))
        acq = f" · acq {m.acquired_on}" if m.acquired_on else ""
        out.append(f"<span class='tag {cls}' title='{e(qty(m.qty))} {e(d.asset)}{e(acq)}, "
                   f"cost {e(money(m.cost))}'>{name}</span>")
    return "".join(out)


def year_page(c: Ctx, year: int | None) -> bytes:
    r = c.r
    if not r.years:
        return c.page("Tax years", "/year", head("Tax years")
                      + "<div class='card muted'>No disposals or income yet.</div>")
    y = year if year in r.years else max(r.years)
    ys = r.years[y]
    pills = "".join(f"<a class='{'on' if k == y else ''}' href='/year?y={k}'>"
                    f"{e(taxyear.label(k))}</a>" for k in reversed(list(r.years)))
    aea = ys.exempt_amount
    kp = (kpi("Net gain", money(ys.net), f"{len(ys.disposals):,} disposals", signed_cls(ys.net))
          + kpi("Proceeds", money(ys.proceeds))
          + kpi("Allowable costs", money(ys.costs), "incl. fees")
          + kpi("Gains / losses", f"{money(ys.gains)}", f"losses {money(ys.losses)}"))
    if aea is not None:
        above = max(Decimal(0), ys.net - aea)
        kp += kpi("Above exempt amount", money(above), f"exempt amount {money(aea)}")
    split = ys.net_split_2024()
    if split:
        kp += (kpi("Net before 30 Oct 2024", money(split[0]), "old rates 10% / 20%",
                   signed_cls(split[0]))
               + kpi("Net from 30 Oct 2024", money(split[1]), "new rates 18% / 24%",
                     signed_cls(split[1])))
    if ys.income:
        kp += kpi("Crypto income", money(ys.income_total), f"{len(ys.income):,} receipts")

    rows = [f"<tr><td class='d'>{d.day}</td><td>{e(d.asset)}</td><td class='n'>{qty(d.qty)}</td>"
            f"<td class='n'>{money(d.proceeds)}</td><td class='n'>{money(d.cost + d.fees)}</td>"
            f"<td class='n {signed_cls(d.gain)}'>{money(d.gain)}</td><td>{_match_tags(d)}</td></tr>"
            for d in ys.disposals]
    foot = (f"<tr><td colspan='3'>Total</td><td class='n'>{money(ys.proceeds)}</td>"
            f"<td class='n'>{money(ys.costs)}</td>"
            f"<td class='n {signed_cls(ys.net)}'>{money(ys.net)}</td><td></td></tr>")
    disp = table([("Date", ""), ("Coin", ""), ("Quantity", "n"), ("Proceeds", "n"),
                  ("Cost incl. fees", "n"), ("Gain", "n"), ("Matched by", "")],
                 rows, "disp", foot, "No disposals this year.")
    body = (head(f"Tax year {ys.label}", f"6 April {y} – 5 April {y + 1}",
                 f"<a class='btn ghost' href='/disposals.csv?year={y}'>Download CSV</a>")
            + f"<div class='pills' style='margin-bottom:18px'>{pills}</div>"
            + f"<div class='kpis'>{kp}</div>"
            + f"""<div class="card flush"><div class="card-h row" style="justify-content:space-between">
<div><h2>Disposals</h2><p class="sub">All disposals of a coin on one day count as one.
Tags show how each was matched: <span class="tag sd">same day</span>
<span class="tag bb">30-day</span> <span class="tag">pool</span>
<span class="tag un">no cost</span> - hover a tag for detail.</p></div>
<input type="search" placeholder="Filter by coin or date…" data-filter="disp"></div>{disp}</div>""")
    if ys.income:
        inc_rows = [f"<tr><td class='d'>{i.day}</td><td>{e(i.asset)}</td>"
                    f"<td class='n'>{qty(i.qty)}</td><td class='n'>{money(i.gbp)}</td>"
                    f"<td class='muted'>{e(i.label)}</td></tr>"
                    for i in sorted(ys.income, key=lambda i: i.day)]
        body += f"""<div class="card flush"><div class="card-h row" style="justify-content:space-between">
<div><h2>Income</h2><p class="sub">Taxed as miscellaneous income, not capital gains. The value
received becomes the coins' cost.</p></div>
<input type="search" placeholder="Filter…" data-filter="inc"></div>
{table([("Date", ""), ("Coin", ""), ("Quantity", "n"), ("Value", "n"), ("Source", "")],
       inc_rows, "inc", f"<tr><td colspan='3'>Total</td><td class='n'>{money(ys.income_total)}</td><td></td></tr>")}</div>"""
    return c.page(f"Tax year {ys.label}", "/year", body)


def holdings(c: Ctx) -> bytes:
    r = c.r
    rows = []
    for a, p in sorted(r.pools.items(), key=lambda kv: -kv[1].cost):
        avg = p.cost / p.qty if p.qty else Decimal(0)
        rows.append(f"<tr><td><a href='/asset?name={quote(a)}'>{e(a)}</a></td>"
                    f"<td class='n'>{qty(p.qty)}</td><td class='n'>{money(p.cost)}</td>"
                    f"<td class='n'>{money(avg) if avg >= Decimal('0.01') else f'£{avg:.6f}'}</td>"
                    f"<td><a href='/asset?name={quote(a)}'>Ledger →</a></td></tr>")
    total = sum((p.cost for p in r.pools.values()), Decimal(0))
    others = [a for a in r.assets if a not in r.pools]
    other_links = ", ".join(f"<a href='/asset?name={quote(a)}'>{e(a)}</a>" for a in others)
    body = (head("Holdings", "Your Section 104 pools: what you hold now and its allowable cost.")
            + f"""<div class="card flush">{table(
                [("Coin", ""), ("Quantity", "n"), ("Pooled cost", "n"), ("Average cost", "n"),
                 ("", "")], rows, "",
                f"<tr><td colspan='2'>Total</td><td class='n'>{money(total)}</td><td colspan='2'></td></tr>",
                "No holdings.")}</div>"""
            + (f"<div class='card'><h2>Coins no longer held</h2><p class='sub'>Open a ledger to "
               f"see every movement and where a balance went negative.</p>{other_links}</div>"
               if others else ""))
    return c.page("Holdings", "/holdings", body)


def ledger_page(c: Ctx, asset: str) -> bytes:
    lines = rpt.ledger(c.r, asset)
    rows, first_neg = [], None
    for i, ln in enumerate(lines):
        ignored = ln.kind.startswith("ignored")
        neg = ln.balance < 0 and not ignored
        anchor = ""
        if neg and first_neg is None:
            first_neg, anchor = i, " id='first-negative'"
        cls = "dim" if ignored else "flag" if neg else ""
        rows.append(f"<tr{anchor} class='{cls}'><td class='d'>{ln.day}</td><td>{e(ln.kind)}</td>"
                    f"<td class='n {signed_cls(ln.qty) if not ignored else ''}'>{qty(ln.qty)}</td>"
                    f"<td class='n'>{money(ln.gbp)}</td><td class='n'>{qty(ln.balance)}</td>"
                    f"<td>{e(ln.note)}</td><td class='muted mono'>{e(ln.source)}</td></tr>")
    jump = (f"<div class='notice err'>The balance goes negative on "
            f"{lines[first_neg].day}. <a href='#first-negative'>Jump there</a> and look for "
            "grey ignored deposits above it.</div>" if first_neg is not None else
            "<div class='notice ok'>The balance never goes negative.</div>")
    body = (head(f"{asset} ledger", f"{len(lines):,} movements · "
                 "<a href='/holdings'>← Holdings</a>",
                 "<input type='search' placeholder='Filter…' data-filter='led'>")
            + jump + f"""<div class="card flush"><div class="card-h"><p class="sub">Every
acquisition and disposal used in the calculation. Grey rows are unclassified deposits and
withdrawals, which are ignored and do not change the balance. Pairs matched as own-wallet
transfers are not shown.</p></div>{table(
        [("Date", ""), ("Kind", ""), ("Quantity", "n"), ("GBP", "n"), ("Balance", "n"),
         ("Note", ""), ("Row", "")], rows, "led", "", "No movements.")}</div>""")
    return c.page(f"{asset} ledger", "/holdings", body)


def rule_form(direction: str, description: str, asset: str = "") -> str:
    if direction not in rules_mod.ACTIONS:
        return ""
    asset_field = (f"<input type='hidden' name='asset' value='{e(asset)}'>"
                   if description == rules_mod.NO_DESCRIPTION else "")
    opts = "".join(f"<option value='{k}'>{e(v.split(' - ')[0])}</option>"
                   for k, v in rules_mod.ACTIONS[direction].items())
    return (f"<form class='inline' method='post' action='/rules'>{asset_field}"
            f"<input type='hidden' name='direction' value='{e(direction)}'>"
            f"<input type='hidden' name='match' value='{e(description)}'>"
            f"<select name='action' aria-label='Treat as'>{opts}</select>"
            f"<button>Apply</button></form>")


def review(c: Ctx) -> bytes:
    r = c.r
    parts = [head("Review", "Rows that are not (fully) in the calculation yet.")]
    if not c.review_count and not c.warnings:
        parts.append("<div class='notice ok'>Nothing to review - every row is classified.</div>")
    parts.append(notices(c.errors, 200))
    if r.movements:
        rows = [f"<tr><td>{e(g.type)}</td><td>{e(g.asset)}</td><td>{e(g.description)}</td>"
                f"<td class='n'>{g.count:,}</td><td class='n'>{qty(g.qty)}</td>"
                f"<td class='n'>{money(g.gbp)}</td><td class='d'>{g.first} – {g.last}</td>"
                f"<td><details><summary>rows</summary><span class='mono muted'>"
                f"{e(', '.join(s.split(':')[-1] for s in g.rows))}</span></details></td>"
                f"<td>{rule_form(g.type, g.description, g.asset)}</td></tr>"
                for g in r.movements]
        parts.append(f"""<div class="card flush"><div class="card-h"><h2>Unclassified deposits &amp;
withdrawals <span class="muted">· {c.unclassified:,} rows in {len(r.movements)} groups</span></h2>
<p class="sub">Left out of the calculation. An ignored <b>deposit</b> means those coins have no
cost, so selling them later counts in full as gain. An ignored <b>withdrawal</b> keeps the coins
in your pool. Pick a treatment to create a rule for the group. {r.paired:,} withdrawal/deposit
pairs were matched automatically as own-wallet transfers.</p></div>{table(
            [("Type", ""), ("Coin", ""), ("Description", ""), ("Rows", "n"), ("Quantity", "n"),
             ("Value", "n"), ("Dates", ""), ("Lines", ""), ("Treat as", "")], rows)}</div>""")
    if c.warnings:
        parts.append(f"""<div class="card"><h2>Warnings <span class="muted">· {len(c.warnings):,}</span></h2>
<p class="sub">Worth checking; these rows are included in the calculation.</p>
<ul class="msgs">{''.join(f'<li>{e(w)}</li>' for w in c.warnings[:300])}</ul></div>""")
    return c.page("Review", "/review", "".join(parts))


def rules_page(c: Ctx) -> bytes:
    rows = [f"<tr><td>{e(rule.direction)}</td><td class='mono'>{e(rule.match)}</td>"
            f"<td>{e(rule.asset or 'any')}</td>"
            f"<td>{e(rules_mod.ACTIONS[rule.direction][rule.action])}</td>"
            f"<td class='n'>{c.r.rule_hits.get(i, 0):,}</td>"
            f"<td><form class='inline' method='post' action='/rules/delete'>"
            f"<input type='hidden' name='index' value='{i}'>"
            f"<button class='danger'>Remove</button></form></td></tr>"
            for i, rule in enumerate(c.rules)]
    body = (head("Rules", "How deposits and withdrawals that Koinly left unlabelled are treated.",
                 "<a class='btn ghost' href='/rules/edit'>Edit as text</a>")
            + f"""<div class="card flush"><div class="card-h"><p class="sub">A rule applies when the
description contains its text (case-insensitive; numbers show as #). The first matching rule
wins. Rows tagged in Koinly, e.g. <code>reward</code>, are never changed. Add rules from the
<a href="/review">Review</a> page.</p></div>{table(
                [("Applies to", ""), ("Description contains", ""), ("Coin", ""),
                 ("Treated as", ""), ("Rows", "n"), ("", "")], rows, "", "", "No rules yet.")}</div>""")
    return c.page("Rules", "/rules", body)


def rules_editor(c: Ctx | None, text: str, error: str | None) -> bytes:
    actions = "".join(
        f"<tr><td>{e(d)}</td><td class='mono'>{e(k)}</td><td>{e(v)}</td></tr>"
        for d, acts in rules_mod.ACTIONS.items() for k, v in acts.items())
    err = f"<div class='notice err'><b>Not saved:</b> {e(error)}</div>" if error else ""
    body = (head("Edit rules", "<a href='/rules'>← Rules</a>") + err + f"""
<div class="card"><p class="sub">A JSON list. Each rule has <code>direction</code> (deposit or
withdrawal), <code>match</code> (text the description contains), <code>action</code> and an
optional <code>asset</code> (only that coin; required when match is
<code>(no description)</code>).</p>
<form method="post" action="/rules/edit">
<textarea name="rules" rows="26" spellcheck="false"
style="width:100%;font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace">{e(text)}</textarea>
<p class="row"><button>Save rules</button><a class="btn ghost" href="/rules">Cancel</a></p></form></div>
<div class="card flush">{table([("Direction", ""), ("Action", ""), ("Meaning", "")], [actions])}</div>""")
    if c is None:
        return layout("Edit rules", "/rules", body)
    return c.page("Edit rules", "/rules", body)


def imports_page(c: Ctx) -> bytes:
    body = (head("Imports", "Everything is recalculated from these files on every page load.")
            + """<form method="post" action="/upload" enctype="multipart/form-data" class="card">
<label class="drop"><input type="file" name="file" accept=".csv" multiple>
<b>Drop CSV files here</b> or click to choose<br>
<span>Koinly transaction export with GBP as base currency, or cryptop generic CSV.
A file with the same name replaces the old one.</span></label></form>"""
            + f"<div class='card flush'>{_files_table(c.files, '/delete')}</div>")
    return c.page("Imports", "/imports", body)


def _files_table(files, action: str) -> str:
    rows = [f"<tr><td>{e(p.name)}</td><td class='n'>{p.stat().st_size / 1024:,.0f} KB</td>"
            f"<td><form class='inline' method='post' action='{action}?name={quote(p.name)}' "
            f"onsubmit=\"return confirm('Delete {e(p.name)}?')\">"
            f"<button class='danger'>Delete</button></form></td></tr>"
            for p in files]
    return table([("File", ""), ("Size", "n"), ("", "")], rows, "", "", "No files yet.")


def _side(s, attr: str) -> str:
    return money(getattr(s, attr)) if s is not None else "<span class='muted'>–</span>"


def compare_page(c: Ctx, files, recon: dict, errors: list[str], warnings: list[str],
                 year: int | None, show_all: bool) -> bytes:
    upload = """<form method="post" action="/compare/upload" enctype="multipart/form-data" class="card">
<label class="drop"><input type="file" name="file" accept=".csv" multiple>
<b>Drop Koinly capital gains reports here</b> or click to choose<br>
<span>In Koinly: Reports &rarr; Capital gains report &rarr; download as CSV, in GBP. Either one
file covering all years or one file per year, not both.</span></label></form>"""
    parts = [head("Compare with Koinly", "Koinly's capital gains report lined up against "
                  "cryptop's, by day and coin.")]
    parts.append(notices(errors, 50))
    if warnings:
        parts.append("<div class='notice'>" + "<br>".join(e(w) for w in warnings) + "</div>")
    if not recon:
        parts.append(upload)
        if files:
            parts.append(f"<div class='card flush'>{_files_table(files, '/compare/delete')}</div>")
        return c.page("Compare", "/compare", "".join(parts))

    # summary across years
    rows = []
    for y, yc in sorted(recon.items(), reverse=True):
        n = len(yc.differing)
        rows.append(f"<tr><td><a href='/compare?y={y}'>{e(yc.label)}</a></td>"
                    f"<td class='n'>{money(yc.koinly_gain)}</td>"
                    f"<td class='n'>{money(yc.cryptop_gain)}</td>"
                    f"<td class='n {signed_cls(yc.diff)}'>{money(yc.diff)}</td>"
                    f"<td class='n'>{n:,}</td></tr>")
    parts.append(f"""<div class="card flush"><div class="card-h"><h2>Net gain by tax year</h2>
<p class="sub">Difference is cryptop minus Koinly. A day is listed as differing when the gain
differs by £{rec.GAIN_TOLERANCE} or more, or only one side has a disposal.</p></div>{table(
        [("Tax year", ""), ("Koinly", "n"), ("cryptop", "n"), ("Difference", "n"),
         ("Differing days", "n")], rows)}</div>""")

    y = year if year in recon else max(recon)
    yc = recon[y]
    pills = "".join(f"<a class='{'on' if k == y else ''}' href='/compare?y={k}'>"
                    f"{e(recon[k].label)}</a>" for k in sorted(recon, reverse=True))
    parts.append(f"<div class='pills' style='margin:4px 0 18px'>{pills}</div>")
    parts.append("<div class='kpis'>"
                 + kpi(f"Koinly net gain {yc.label}", money(yc.koinly_gain))
                 + kpi(f"cryptop net gain {yc.label}", money(yc.cryptop_gain))
                 + kpi("Difference", money(yc.diff), "cryptop minus Koinly", signed_cls(yc.diff))
                 + kpi("Days that differ", f"{len(yc.differing):,}",
                       f"of {len(yc.lines):,} disposal days")
                 + "</div>")
    by_asset = yc.by_asset()
    if by_asset:
        arows = [f"<tr><td>{e(a)}</td><td class='n'>{n:,}</td>"
                 f"<td class='n {signed_cls(d)}'>{money(d)}</td></tr>" for a, n, d in by_asset]
        parts.append(f"""<div class="card flush"><div class="card-h"><h2>Where the difference is</h2>
<p class="sub">By coin. Start with the largest.</p></div>{table(
            [("Coin", ""), ("Days", "n"), ("Gain difference", "n")], arows)}</div>""")
    lines = yc.lines if show_all else yc.differing
    drows = []
    for ln in lines:
        k, cp = ln.koinly, ln.cryptop
        drows.append(
            f"<tr class='{'' if ln.differs else 'dim'}'><td class='d'>{ln.day}</td>"
            f"<td><a href='/asset?name={quote(ln.asset)}'>{e(ln.asset)}</a></td>"
            f"<td class='n'>{qty(k.qty) if k else '–'}</td><td class='n'>{qty(cp.qty) if cp else '–'}</td>"
            f"<td class='n'>{_side(k, 'proceeds')}</td><td class='n'>{_side(cp, 'proceeds')}</td>"
            f"<td class='n'>{_side(k, 'cost')}</td><td class='n'>{_side(cp, 'cost')}</td>"
            f"<td class='n'>{_side(k, 'gain')}</td><td class='n'>{_side(cp, 'gain')}</td>"
            f"<td class='n {signed_cls(ln.gain_diff)}'>{money(ln.gain_diff)}</td>"
            f"<td><span class='tag{' un' if ln.koinly is None or ln.cryptop is None else ''}'>"
            f"{e(ln.status)}</span><div class='muted' style='font-size:12.5px'>{e(ln.hint)}</div></td></tr>")
    toggle = (f"<a class='btn ghost' href='/compare?y={y}'>Only differences</a>" if show_all
              else f"<a class='btn ghost' href='/compare?y={y}&amp;all=1'>Show all days</a>")
    parts.append(f"""<div class="card flush"><div class="card-h row" style="justify-content:space-between">
<div><h2>{'All disposal days' if show_all else 'Days that differ'}</h2><p class="sub">Largest
difference first. Costs include fees. Koinly may deduct fees from proceeds rather than add them to
cost, so compare the gain columns first.</p></div>
<div class="row"><input type="search" placeholder="Filter by coin or date…" data-filter="cmp">{toggle}</div>
</div>{table([("Date", ""), ("Coin", ""), ("Qty Koinly", "n"), ("Qty cryptop", "n"),
              ("Proceeds K", "n"), ("Proceeds c", "n"), ("Cost K", "n"), ("Cost c", "n"),
              ("Gain K", "n"), ("Gain c", "n"), ("Difference", "n"), ("", "")],
             drows, "cmp", "", "No differences this year.")}</div>""")
    parts.append(f"""<details class="card"><summary><b>Koinly reports</b> · {len(files)} file(s) -
upload or replace</summary><div style="margin-top:14px">{upload}
<div class="card flush" style="margin:0">{_files_table(files, '/compare/delete')}</div></div></details>""")
    return c.page(f"Compare {yc.label}", "/compare", "".join(parts))


def message(title: str, text: str, back: str = "/", status_err: bool = True) -> bytes:
    return layout(title, "", head(title)
                  + f"<div class='notice{' err' if status_err else ''}'>{text}</div>"
                  + f"<a class='btn ghost' href='{e(back)}'>Back</a>")
