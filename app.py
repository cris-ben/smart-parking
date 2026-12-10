"""
Web application server for the Smart Parking Management System.

Run with:
    python app.py
"""

import argparse
import json
import mimetypes
import os
import secrets
import threading
import time
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from parking_core import MAX_LOGIN_ATTEMPTS, ParkingError, ParkingManager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
SESSION_COOKIE_NAME = "parking_admin_session"
LOCKOUT_SECONDS = 30


class AdminSessionStore:
    """In-memory admin sessions and login attempt tracking."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = set()
        self._attempts = {}  # client_key -> {"count": int, "locked_until": float}

    def is_logged_in(self, token):
        if not token:
            return False
        with self._lock:
            return token in self._sessions

    def create_session(self):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions.add(token)
        return token

    def revoke_session(self, token):
        if not token:
            return
        with self._lock:
            self._sessions.discard(token)

    def check_lockout(self, client_key):
        """Return remaining lockout seconds (0 if not locked)."""
        with self._lock:
            info = self._attempts.get(client_key)
            if not info:
                return 0
            remaining = info["locked_until"] - time.monotonic()
            if remaining <= 0:
                if info["locked_until"] > 0:
                    self._attempts.pop(client_key, None)
                return 0
            return int(remaining) + 1

    def record_failure(self, client_key):
        """Record a failed attempt; return (attempts_left, locked_seconds)."""
        with self._lock:
            info = self._attempts.setdefault(
                client_key, {"count": 0, "locked_until": 0.0}
            )
            info["count"] += 1
            attempts_left = max(0, MAX_LOGIN_ATTEMPTS - info["count"])
            if attempts_left == 0:
                info["locked_until"] = time.monotonic() + LOCKOUT_SECONDS
                info["count"] = 0
                return 0, LOCKOUT_SECONDS
            return attempts_left, 0

    def reset_failures(self, client_key):
        with self._lock:
            self._attempts.pop(client_key, None)

    def attempts_remaining(self, client_key):
        with self._lock:
            info = self._attempts.get(client_key)
            if not info:
                return MAX_LOGIN_ATTEMPTS
            if info["locked_until"] > time.monotonic():
                return 0
            return max(0, MAX_LOGIN_ATTEMPTS - info["count"])


def make_handler_class(manager, sessions, static_dir=STATIC_DIR):
    """Create a request handler bound to a ParkingManager and AdminSessionStore."""

    class ParkingHTTPHandler(BaseHTTPRequestHandler):
        server_version = "SmartParkingHTTP/1.0"

        def log_message(self, format, *args):
            # Keep console logs concise and clean
            pass

        def _client_key(self):
            return self.client_address[0] if self.client_address else "local"

        def _get_session_token(self):
            cookie_header = self.headers.get("Cookie")
            if not cookie_header:
                return None
            jar = cookies.SimpleCookie()
            try:
                jar.load(cookie_header)
            except cookies.CookieError:
                return None
            morsel = jar.get(SESSION_COOKIE_NAME)
            return morsel.value if morsel else None

        def _is_admin(self):
            return sessions.is_logged_in(self._get_session_token())

        def _send_json(self, status_code, payload, extra_headers=None):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for key, value in extra_headers.items():
                    self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_text(self, status_code, text, content_type="text/plain; charset=utf-8", filename=None):
            body = text.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if filename:
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{filename}"'
                )
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise ParkingError("Invalid Content-Length header.") from exc
            if length <= 0:
                return {}
            if length > 1024 * 64:
                raise ParkingError("Request body too large.", 413)
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ParkingError("Invalid JSON request body.") from exc
            if not isinstance(data, dict):
                raise ParkingError("JSON body must be an object.")
            return data

        def _require_admin(self):
            if not self._is_admin():
                raise ParkingError("Admin login required.", 401)

        def _serve_static(self, url_path):
            rel_path = "index.html" if url_path == "/" else url_path.lstrip("/")
            normalized = os.path.normpath(rel_path)
            if normalized.startswith("..") or os.path.isabs(normalized):
                self._send_json(403, {"error": "Forbidden."})
                return
            full_path = os.path.abspath(os.path.join(static_dir, normalized))
            static_root = os.path.abspath(static_dir)
            if not (full_path == static_root or full_path.startswith(static_root + os.sep)):
                self._send_json(403, {"error": "Forbidden."})
                return
            if not os.path.isfile(full_path):
                self._send_json(404, {"error": "Not found."})
                return

            mime_type, _ = mimetypes.guess_type(full_path)
            if not mime_type:
                mime_type = "application/octet-stream"
            if mime_type.startswith("text/") or mime_type in (
                "application/javascript",
                "application/json",
            ):
                mime_type = f"{mime_type}; charset=utf-8"

            with open(full_path, "rb") as file:
                data = file.read()
            self.send_response(200)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            try:
                if path == "/api/status":
                    self._send_json(200, manager.get_status())
                elif path == "/api/search":
                    number = query.get("number", [""])[0]
                    self._send_json(200, manager.search_vehicle(number))
                elif path.startswith("/api/receipts/"):
                    receipt_no = path[len("/api/receipts/"):].strip("/")
                    receipt_text = manager.get_receipt_text(receipt_no)
                    if query.get("download", ["0"])[0] == "1":
                        self._send_text(
                            200,
                            receipt_text,
                            filename=f"receipt_{receipt_no}.txt",
                        )
                    else:
                        self._send_json(
                            200,
                            {
                                "receipt_no": receipt_no,
                                "receipt_text": receipt_text,
                            },
                        )
                elif path == "/api/admin/status":
                    client_key = self._client_key()
                    self._send_json(
                        200,
                        {
                            "password_state": manager.admin_password_state(),
                            "logged_in": self._is_admin(),
                            "attempts_remaining": sessions.attempts_remaining(
                                client_key
                            ),
                            "locked_seconds": sessions.check_lockout(client_key),
                        },
                    )
                elif path == "/api/admin/records":
                    self._require_admin()
                    self._send_json(200, manager.get_records())
                elif path == "/api/admin/daily":
                    self._require_admin()
                    date_text = query.get("date", [""])[0]
                    self._send_json(200, manager.get_daily_report(date_text))
                elif path == "/api/admin/monthly":
                    self._require_admin()
                    month_text = query.get("month", [""])[0]
                    self._send_json(200, manager.get_monthly_report(month_text))
                elif path.startswith("/api/"):
                    self._send_json(404, {"error": "API endpoint not found."})
                else:
                    self._serve_static(path)
            except ParkingError as exc:
                self._send_json(exc.status_code, {"error": exc.message})
            except Exception:
                self._send_json(500, {"error": "Internal server error."})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()

                if path == "/api/entry":
                    result = manager.vehicle_entry(
                        body.get("vehicle_number", ""),
                        body.get("vehicle_type", ""),
                    )
                    self._send_json(201, result)

                elif path == "/api/exit":
                    result = manager.vehicle_exit(body.get("vehicle_number", ""))
                    self._send_json(200, result)

                elif path == "/api/admin/setup":
                    manager.setup_admin_password(
                        body.get("password", ""),
                        body.get("confirm", ""),
                    )
                    token = sessions.create_session()
                    sessions.reset_failures(self._client_key())
                    cookie_val = (
                        f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/"
                    )
                    self._send_json(
                        201,
                        {"logged_in": True, "password_state": "configured"},
                        extra_headers={"Set-Cookie": cookie_val},
                    )

                elif path == "/api/admin/login":
                    client_key = self._client_key()
                    locked = sessions.check_lockout(client_key)
                    if locked > 0:
                        raise ParkingError(
                            f"Too many wrong attempts. Try again in {locked} seconds.",
                            429,
                        )
                    password = body.get("password", "")
                    if manager.verify_admin_password(password):
                        sessions.reset_failures(client_key)
                        token = sessions.create_session()
                        cookie_val = (
                            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/"
                        )
                        self._send_json(
                            200,
                            {"logged_in": True, "password_state": "configured"},
                            extra_headers={"Set-Cookie": cookie_val},
                        )
                    else:
                        left, lock_sec = sessions.record_failure(client_key)
                        if lock_sec > 0:
                            msg = (
                                f"Wrong password. Access locked for {lock_sec} seconds."
                            )
                            code = 429
                        else:
                            msg = f"Wrong password. Attempts left: {left}"
                            code = 401
                        self._send_json(
                            code,
                            {
                                "error": msg,
                                "attempts_remaining": left,
                                "locked_seconds": lock_sec,
                            },
                        )

                elif path == "/api/admin/logout":
                    sessions.revoke_session(self._get_session_token())
                    expired = (
                        f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
                    )
                    self._send_json(
                        200,
                        {"logged_in": False},
                        extra_headers={"Set-Cookie": expired},
                    )

                else:
                    self._send_json(404, {"error": "API endpoint not found."})

            except ParkingError as exc:
                self._send_json(exc.status_code, {"error": exc.message})
            except Exception:
                self._send_json(500, {"error": "Internal server error."})

    return ParkingHTTPHandler


def create_server(host="127.0.0.1", port=8000, data_dir=None, static_dir=STATIC_DIR):
    """Create and return a configured ThreadingHTTPServer."""
    manager = ParkingManager(base_dir=data_dir or BASE_DIR)
    sessions = AdminSessionStore()
    handler_cls = make_handler_class(manager, sessions, static_dir=static_dir)
    return ThreadingHTTPServer((host, port), handler_cls)


def main():
    parser = argparse.ArgumentParser(
        description="Smart Parking Management System Web App"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default 8000)")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the web browser on startup",
    )
    args = parser.parse_args()

    server = create_server(host=args.host, port=args.port)
    actual_host, actual_port = server.server_address
    url = f"http://{actual_host}:{actual_port}"
    print(f"Smart Parking Web App running at {url}")
    print("Press Ctrl+C to stop the server.")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
