"""Web server (standard library only). Pages are rendered by cryptop.ui.

Environment:
    CRYPTOP_DATA      data directory (default /data); uploads go in <data>/imports
    CRYPTOP_PORT      port to listen on (default 8080)
    CRYPTOP_PASSWORD  optional - if set, a login page asks for it (no username)
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import os
import re
import secrets
import time
from email.parser import BytesParser
from email.policy import HTTP
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import __version__
from . import reconcile
from . import report as rpt
from . import rules as rules_mod
from . import ui
from .uk import taxyear

MAX_UPLOAD = 100 * 1024 * 1024
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
SESSION_COOKIE = "cryptop_session"
SESSION_DAYS = 30
e = ui.e


# ---------------------------------------------------------------- storage

def data_dir() -> Path:
    return Path(os.environ.get("CRYPTOP_DATA", "/data"))


def imports_dir() -> Path:
    d = data_dir() / "imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def import_files() -> list[Path]:
    return sorted(p for p in imports_dir().glob("*.csv") if p.is_file())


def koinly_dir() -> Path:
    """Koinly capital gains reports, kept apart from the transaction imports."""
    d = data_dir() / "koinly-gains"
    d.mkdir(parents=True, exist_ok=True)
    return d


def koinly_files() -> list[Path]:
    return sorted(p for p in koinly_dir().glob("*.csv") if p.is_file())


def compare_page(year: int | None, show_all: bool) -> bytes:
    c = context()
    files = koinly_files()
    rows, errors, warnings = reconcile.load(files)
    disposals = [d for ys in c.r.years.values() for d in ys.disposals]
    recon = reconcile.compare(disposals, rows) if rows else {}
    return ui.compare_page(c, files, recon, errors, warnings, year, show_all)


def save_uploads(target: Path, content_type: str, body: bytes) -> int:
    saved = 0
    for name, data in parse_uploads(content_type, body):
        safe = safe_name(name)
        if safe:
            (target / safe).write_bytes(data)
            saved += 1
    return saved


def delete_upload(folder: Path, name: str) -> None:
    safe = safe_name(name)
    target = folder / (safe or "")
    if safe and target.is_file() and target.parent == folder:
        target.unlink()


def rules_path() -> Path:
    return data_dir() / "rules.json"


def load_rules() -> list:
    return rules_mod.load(rules_path())


def storage_problem() -> str | None:
    """Explain why the data directory is unusable, or None if it is fine."""
    d = data_dir()
    try:
        probe = imports_dir() / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return None
    except OSError as exc:
        return (f"Cannot write to {d}: {exc.strerror or exc}. The container runs as "
                f"uid {os.getuid()} gid {os.getgid()} - give that user write access to the "
                "dataset mounted at /data (TrueNAS: Datasets > Permissions > owner 'apps'), "
                "then restart the stack.")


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


def context() -> ui.Ctx:
    return ui.Ctx(*compute())


# ---------------------------------------------------------------- pages kept for callers/tests

def render(year: int | None = None) -> bytes:
    """Overview page."""
    return ui.overview(context())


def render_asset(asset: str) -> bytes:
    return ui.ledger_page(context(), asset)


def disposals_csv(year: int) -> bytes:
    _, r, _, _, _ = compute()
    ys = r.years.get(year)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "asset", "quantity", "proceeds_gbp", "fees_gbp", "cost_gbp",
                "gain_gbp", "matching"])
    for d in (ys.disposals if ys else []):
        matching = "; ".join(f"{m.rule} {m.qty}" + (f" (acq {m.acquired_on})" if m.acquired_on else "")
                             for m in d.matches)
        w.writerow([d.day.isoformat(), d.asset, d.qty, f"{d.proceeds:.2f}", f"{d.fees:.2f}",
                    f"{d.cost:.2f}", f"{d.gain:.2f}", matching])
    return buf.getvalue().encode()


# ---------------------------------------------------------------- uploads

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


# ---------------------------------------------------------------- login sessions

def _password() -> str:
    return os.environ.get("CRYPTOP_PASSWORD", "")


def _session_key() -> bytes:
    """Signing key: a random secret kept in the data dir, mixed with the password, so
    changing the password logs everyone out. Falls back to an in-memory secret."""
    global _MEM_SECRET
    path = data_dir() / ".session-secret"
    try:
        if not path.exists():
            path.write_bytes(secrets.token_bytes(32))
            path.chmod(0o600)
        secret = path.read_bytes()
    except OSError:
        secret = _MEM_SECRET
    return hashlib.sha256(secret + _password().encode()).digest()


_MEM_SECRET = secrets.token_bytes(32)


def make_session(now: float | None = None) -> str:
    exp = str(int((now or time.time()) + SESSION_DAYS * 86400))
    sig = hmac.new(_session_key(), exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_session(token: str, now: float | None = None) -> bool:
    exp, _, sig = token.partition(".")
    if not exp.isdigit() or int(exp) < (now or time.time()):
        return False
    good = hmac.new(_session_key(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good)


def login_page(error: bool = False, nxt: str = "/") -> bytes:
    err = "<p class='neg' style='margin:0 0 12px'>Wrong password.</p>" if error else ""
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Log in · cryptop</title>
<style>{ui.CSS}
.login{{max-width:360px;margin:12vh auto 0;padding:0 20px}}
.login .card{{padding:28px}}
.login input[type=password]{{font:inherit;width:100%;padding:10px 12px;border-radius:8px;
border:1px solid var(--line-strong);background:var(--surface);color:var(--fg);margin:6px 0 14px}}
.login button{{width:100%;padding:10px}}
</style></head><body><div class="login">
<p class="brand" style="font-size:20px;margin-bottom:18px"><i></i>cryptop</p>
<form class="card" method="post" action="/login">
<label for="pw" class="muted">Password</label>{err}
<input id="pw" type="password" name="password" autocomplete="current-password" autofocus required>
<input type="hidden" name="next" value="{e(nxt)}">
<button>Log in</button></form></div></body></html>""".encode()


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "cryptop"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _cookie(self, name: str) -> str:
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _authed(self) -> bool:
        return not _password() or valid_session(self._cookie(SESSION_COOKIE))

    def _send(self, body: bytes, ctype="text/html; charset=utf-8", status=200, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to="/", cookie: str | None = None):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", to)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def _form(self, body: bytes) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace"),
                                             keep_blank_values=True).items()}

    def _storage_gate(self) -> bool:
        problem = storage_problem()
        if problem:
            self._send(ui.message("Storage problem", e(problem)), status=500)
            return False
        return True

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/healthz":
            return self._send(b"ok", "text/plain")
        if url.path == "/login":
            return self._send(login_page(nxt=q.get("next", ["/"])[0]))
        if url.path == "/logout":
            return self._redirect("/login", f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
        if not self._authed():
            return self._redirect("/login?next=" + quote(self.path, safe=""))
        if not self._storage_gate():
            return
        yv = (q.get("y") or q.get("year") or [""])[0]
        year = int(yv) if yv.isdigit() else None
        routes = {
            "/": lambda: ui.overview(context()),
            "/year": lambda: ui.year_page(context(), year),
            "/holdings": lambda: ui.holdings(context()),
            "/review": lambda: ui.review(context()),
            "/rules": lambda: ui.rules_page(context()),
            "/imports": lambda: ui.imports_page(context()),
        }
        if url.path in routes:
            return self._send(routes[url.path]())
        if url.path == "/compare":
            return self._send(compare_page(year, q.get("all", [""])[0] == "1"))
        if url.path == "/rules/edit":
            try:
                text, err = rules_mod.to_json(load_rules()), None
            except (ValueError, KeyError) as exc:
                text, err = rules_path().read_text(), str(exc)
            return self._send(ui.rules_editor(context() if err is None else None, text, err))
        if url.path == "/asset" and q.get("name"):
            return self._send(ui.ledger_page(context(), q["name"][0].upper()))
        if url.path == "/disposals.csv" and year:
            return self._send(disposals_csv(year), "text/csv; charset=utf-8", extra={
                "Content-Disposition":
                    f'attachment; filename="disposals-{taxyear.label(year).replace("/", "-")}.csv"'})
        self._send(ui.message("Not found", "That page does not exist."), status=404)

    def do_POST(self):
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            return self._send(b"upload too large", "text/plain", 413)
        body = self.rfile.read(length)

        if url.path == "/login":
            form = self._form(body)
            nxt = form.get("next", "/")
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = "/"
            pw = _password()
            if pw and hmac.compare_digest(form.get("password", "").encode(), pw.encode()):
                cookie = (f"{SESSION_COOKIE}={make_session()}; Path=/; HttpOnly; SameSite=Strict; "
                          f"Max-Age={SESSION_DAYS * 86400}")
                return self._redirect(nxt, cookie)
            time.sleep(1)  # slow down guessing
            return self._send(login_page(error=True, nxt=nxt), status=401)

        if not self._authed():
            return self._redirect("/login")
        if not self._storage_gate():
            return

        uploads = {"/upload": (imports_dir, "/imports"),
                   "/compare/upload": (koinly_dir, "/compare")}
        deletes = {"/delete": (imports_dir, "/imports"),
                   "/compare/delete": (koinly_dir, "/compare")}
        if url.path in uploads:
            folder, back = uploads[url.path]
            if not save_uploads(folder(), self.headers.get("Content-Type", ""), body):
                return self._send(ui.message("Nothing uploaded", "Only .csv files are accepted.",
                                             back), status=400)
            return self._redirect(back)
        if url.path in deletes:
            folder, back = deletes[url.path]
            delete_upload(folder(), parse_qs(url.query).get("name", [""])[0])
            return self._redirect(back)
        if url.path == "/rules":
            form = self._form(body)
            try:
                rule = rules_mod.validate(form.get("direction", ""), form.get("match", ""),
                                          form.get("action", ""), form.get("asset", ""))
            except ValueError as exc:
                return self._send(ui.message("Rule not saved", e(str(exc)), "/review"), status=400)
            rules = [x for x in load_rules()
                     if (x.direction, x.match, x.asset) != (rule.direction, rule.match, rule.asset)]
            rules_mod.save(rules_path(), rules + [rule])
            return self._redirect("/review")
        if url.path == "/rules/edit":
            text = self._form(body).get("rules", "")
            try:
                rules = rules_mod.from_json(text)
            except ValueError as exc:  # includes JSON syntax errors
                return self._send(ui.rules_editor(None, text, str(exc)), status=400)
            rules_mod.save(rules_path(), rules)
            return self._redirect("/rules")
        if url.path == "/rules/delete":
            rules = load_rules()
            idx = self._form(body).get("index", "")
            if idx.isdigit() and int(idx) < len(rules):
                del rules[int(idx)]
                rules_mod.save(rules_path(), rules)
            return self._redirect("/rules")
        self._send(ui.message("Not found", "That page does not exist."), status=404)


def serve(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = port or int(os.environ.get("CRYPTOP_PORT", "8080"))
    problem = storage_problem()
    if problem:
        print(f"WARNING: {problem}", flush=True)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"cryptop {__version__} listening on http://{host}:{port} (data: {data_dir()})"
          + (" - password required" if _password() else ""), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
