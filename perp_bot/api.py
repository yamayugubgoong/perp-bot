"""Small internal HTTP API so the harness web can manage rule sets.

Only reachable on the private Docker network shared with harness (no port is published on the host),
and every call except /health needs  Authorization: Bearer <API_TOKEN>.
This API only touches rule sets and reads scan results — it must never get order / key endpoints.

GET    /health
GET    /api/rules                 → {"rules": [...], "limits": {...}}
POST   /api/rules                 body: rule            → {"rule": {...}}
PUT    /api/rules/<id>            body: rule            → {"rule": {...}}
DELETE /api/rules/<id>                                  → {"ok": true}
GET    /api/status                → {"last_scan_at", "results": {rule_id: rows}, "muted": [...]}
The caller may name the person making a change with  X-User: <username>.
"""
import hmac
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import rules as R

MAX_BODY = 32 * 1024


def make_handler(store, token: str, on_change):
    class Handler(BaseHTTPRequestHandler):
        server_version = "perp-bot"
        sys_version = ""

        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authed(self) -> bool:
            got = self.headers.get("Authorization", "")
            ok = bool(token) and hmac.compare_digest(got.encode(), f"Bearer {token}".encode())
            if not ok:
                self._json(401, {"error": "unauthorized"})
            return ok

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("ข้อมูลใหญ่เกินไป")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                raise ValueError("JSON ไม่ถูกต้อง")

        def _user(self) -> str:
            u = re.sub(r"[^\w.@-]", "", self.headers.get("X-User", ""))[:40]
            return f"web:{u}" if u else "web"

        def _rule_id(self) -> int | None:
            m = re.fullmatch(r"/api/rules/(\d+)", self.path.split("?")[0])
            return int(m.group(1)) if m else None

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                return self._json(200, {"ok": True})
            if not self._authed():
                return
            if path == "/api/rules":
                return self._json(200, {"rules": store.rules(), "limits": {
                    "max_rules": R.MAX_RULES, "sorts": R.SORTS, "rsi_tfs": R.RSI_TFS,
                    "oi_windows": list(R.OI_WINDOWS), "funding_intervals": list(R.FUNDING_INTERVALS)}})
            if path == "/api/status":
                last = store.get("last_scan") or {}
                return self._json(200, {"last_scan_at": last.get("at"), "results": last.get("results", {}),
                                        "muted": store.muted()})
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._authed():
                return
            if self.path.split("?")[0] != "/api/rules":
                return self._json(404, {"error": "not found"})
            try:
                if len(store.rules()) >= R.MAX_RULES:
                    raise ValueError(f"มีได้สูงสุด {R.MAX_RULES} ชุด")
                rule = R.normalize(self._body())
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            rid = store.add_rule(rule, by=self._user())
            on_change()
            self._json(201, {"rule": store.rule(rid)})

        def do_PUT(self):
            if not self._authed():
                return
            rid = self._rule_id()
            if rid is None:
                return self._json(404, {"error": "not found"})
            try:
                rule = R.normalize(self._body())
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            if not store.update_rule(rid, rule, by=self._user()):
                return self._json(404, {"error": "ไม่มีชุดนี้แล้ว"})
            on_change()
            self._json(200, {"rule": store.rule(rid)})

        def do_DELETE(self):
            if not self._authed():
                return
            rid = self._rule_id()
            if rid is None or not store.delete_rule(rid):
                return self._json(404, {"error": "ไม่มีชุดนี้แล้ว"})
            on_change()
            self._json(200, {"ok": True})

    return Handler


def serve(store, token: str, port: int, on_change) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(store, token, on_change))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
