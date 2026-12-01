"""Remote control: a phone watches and drives the open desktop Bridge (#1).

DECISIONS 2026-12-02 (Benz; for the maintainer to look at). The desktop engine
may listen on the local network, and only while a person has turned
Settings > Remote control on. What a paired phone may do is the fixed
allowlist below: read status, start, pause and stop Collection QA and
proofreading, and ask the desktop to show a verse. Nothing it sends writes
Scripture, a heading, an alignment or a decision, and no Scripture text is
in anything it can read.

**Where it runs.** In a thread of the desktop's own engine process, because
that is the only place the open session lives. It is imported only by
`main.py`, which hands the engine a `RemoteHost` (`engine.remote_host`):
`bridge_service.py` and the stdio transport still import no server code
(`test_the_stdio_path_never_imports_the_server`).

**One request at a time.** The dispatcher assumes it. The stdio loop and this
server take the same lock (`main.py` creates it), so a phone's request waits
for the desktop's and the other way round. A phone's request gives up after
`LOCK_TIMEOUT_SECONDS` with "busy" rather than queueing without end, and
gives up at once when remote control is turned off while it waits (stopping
would otherwise wait for a request that waits for the stop).

**Identity.** Pairing, never a password: the desktop shows a six-digit code,
single use, `PAIRING_TTL_SECONDS` long, dead after `PAIRING_ATTEMPTS` wrong
guesses. The phone trades it for a random device token, of which only the
sha256 is kept (`remote_devices` in the workspace settings). Revoking a device
removes its hash. A phone acts as the desktop's chosen user: there is no
second account, and it can do nothing that user could not.

**HTTPS** comes from `tc_ai_bridge.remote_tls`: a name-constrained local CA,
made once, and a server certificate made at each start. The server key is on
disk only for the moment uvicorn reads it.
"""
# No `from __future__ import annotations`: FastAPI reads the handlers' annotations
# at runtime, and `Request` is imported inside create_app (fastapi loads only when
# remote control is turned on), where a string annotation could not be resolved.
import hashlib
import hmac
import os
import secrets
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from greek_room_engine.protocol import EngineRequest, EngineResponse

DEFAULT_PORT = 8766
PAIRING_TTL_SECONDS = 300
PAIRING_ATTEMPTS = 5
LOCK_TIMEOUT_SECONDS = 30.0
START_TIMEOUT_SECONDS = 15.0
MAX_DEVICES = 20

#: Methods a phone may call, and nothing else. Read-only except the job
#: controls, each of which the desktop could do with one click, and
#: `remote.navigate`, which the desktop UI accepts or refuses itself.
ALLOWED_METHODS = frozenset({
    "ping",
    "remote.state",
    "remote.navigate",
    "collection.qaStatus",
    "collection.runChecks",
    "collection.pauseChecks",
    "collection.cancelChecks",
    "proofreading.status",
    "proofreading.preflight",
    "proofreading.report",
    "proofreading.start",
    "proofreading.pause",
    "proofreading.cancel",
})

#: After one of these succeeds, the desktop UI re-reads its run state, so a
#: run the phone started holds the desktop exactly as one started there.
JOB_METHODS = frozenset({
    "collection.runChecks", "collection.pauseChecks", "collection.cancelChecks",
    "proofreading.start", "proofreading.pause", "proofreading.cancel",
})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _log(message: str) -> None:
    # stderr is the engine log (sidecar.rs relays it); stdout is the protocol.
    print(f"[remote] {message}", file=sys.stderr, flush=True)


def default_folder() -> Path:
    from tc_ai_bridge.secret_store import _default_app_root

    return _default_app_root() / "remote"


def default_ui_dir() -> Path:
    """The built PWA (`npm run build:remote`). Installed: Tauri ships it as the
    `remote-ui` resource beside `resources/`, whose path the shell passes as
    --resources-dir. From source: `src-tauri/remote-ui`."""
    explicit = os.environ.get("BRIDGE_REMOTE_UI_DIR", "").strip()
    if explicit:
        return Path(explicit)
    bundled = os.environ.get("BRIDGE_BUNDLED_RESOURCES_DIR", "").strip()
    if bundled:
        candidate = Path(bundled).parent / "remote-ui"
        if (candidate / "index.html").is_file():
            return candidate
    return Path(__file__).resolve().parent.parent / "src-tauri" / "remote-ui"


class RemoteError(RuntimeError):
    """A refusal shown to the person at the desktop."""


class RemoteHost:
    def __init__(
        self,
        engine: Any,
        request_lock: Any,
        *,
        folder: Path | None = None,
        ui_dir: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        host: str = "0.0.0.0",
    ) -> None:
        self.engine = engine
        self.request_lock = request_lock
        self.folder = Path(folder) if folder is not None else default_folder()
        self.ui_dir = Path(ui_dir) if ui_dir is not None else default_ui_dir()
        self.clock = clock
        self.host = host
        self._state_lock = threading.Lock()
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._port = 0
        self._addresses: tuple[str, ...] = ()
        self._names: tuple[str, ...] = ()
        self._error: str | None = None
        self._started_at: str | None = None
        self._pairing: dict[str, Any] | None = None
        self._last_seen: dict[str, str] = {}

    # -- settings ------------------------------------------------------------

    @property
    def _settings(self) -> Any:
        return self.engine.settings

    def _devices(self) -> list[dict[str, Any]]:
        stored = self._settings.data.get("remote_devices")
        return [dict(d) for d in stored if isinstance(d, dict)] if isinstance(stored, list) else []

    def _save_devices(self, devices: list[dict[str, Any]]) -> None:
        self._settings.data["remote_devices"] = devices
        self._settings.save_sanitized()

    @property
    def autostart_wanted(self) -> bool:
        return bool(self._settings.data.get("remote_control_autostart"))

    def _set_autostart(self, value: bool) -> None:
        if bool(self._settings.data.get("remote_control_autostart")) != bool(value):
            self._settings.data["remote_control_autostart"] = bool(value)
            self._settings.save_sanitized()

    @property
    def saved_port(self) -> int:
        try:
            port = int(self._settings.data.get("remote_control_port") or DEFAULT_PORT)
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        return port if 1024 <= port <= 65535 else DEFAULT_PORT

    # -- desktop side (called from the dispatcher, under the request lock) ----

    @property
    def running(self) -> bool:
        return self._running

    def status(self) -> dict[str, Any]:
        from tc_ai_bridge.remote_tls import LocalAuthority

        authority = LocalAuthority(self.folder)
        pairing = self._live_pairing()
        port = self._port or self.saved_port
        return {
            "state": "running" if self._running else ("failed" if self._error else "stopped"),
            "error": self._error,
            "port": port,
            "startedAt": self._started_at,
            "urls": [f"https://{a}:{port}/" for a in self._addresses if a != "127.0.0.1"]
                    + [f"https://{n}:{port}/" for n in self._names if n != "localhost"],
            "caFingerprint": authority.fingerprint() if authority.exists() else None,
            "caPath": str(authority.cert_path),
            "uiAvailable": (self.ui_dir / "index.html").is_file(),
            "autostart": self.autostart_wanted,
            "pairing": None if pairing is None else {
                "code": pairing["code"], "expiresInSeconds": max(0, int(pairing["expires"] - self.clock())),
            },
            "devices": [
                {"deviceId": d.get("deviceId"), "name": d.get("name"), "pairedAt": d.get("pairedAt"),
                 "lastSeenAt": self._last_seen.get(str(d.get("deviceId"))) or d.get("lastSeenAt")}
                for d in self._devices()
            ],
        }

    def start(self, port: int | None = None) -> dict[str, Any]:
        try:
            import uvicorn

            from tc_ai_bridge.remote_tls import LocalAuthority
        except ImportError as exc:  # a source install without the server extra
            raise RemoteError(f"Remote control needs a package this install lacks ({exc.name}).") from exc

        port = int(port or self.saved_port)
        if not 1024 <= port <= 65535:
            raise RemoteError("Choose a port between 1024 and 65535.")
        with self._state_lock:
            if self._running:
                raise RemoteError(f"Remote control is already on, on port {self._port}.")
            self._error = None
        if self._port_in_use(port):
            # Kept for Settings: at autostart nobody is there to see the raise.
            self._error = f"Something on this computer already answers on port {port}. Choose another port."
            raise RemoteError(self._error)
        authority = LocalAuthority(self.folder)
        issued = authority.issue_server()
        cert_path = self.folder / "server.crt"
        key_path = self.folder / f"server-{uuid.uuid4().hex}.key"
        cert_path.write_bytes(issued.cert_pem)
        key_path.write_bytes(issued.key_pem)
        try:
            os.chmod(key_path, 0o600)
        except (OSError, NotImplementedError):
            pass
        try:
            config = uvicorn.Config(
                self.create_app(), host=self.host, port=port, ssl_certfile=str(cert_path),
                ssl_keyfile=str(key_path), log_level="warning", access_log=False, lifespan="off",
                timeout_graceful_shutdown=2,
            )
            config.load()  # reads the key into the SSL context; the file can go
        finally:
            try:
                key_path.unlink()
            except OSError:
                pass
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, name="bridge-remote-control", daemon=True)
        thread.start()
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while time.monotonic() < deadline and not server.started and thread.is_alive():
            time.sleep(0.05)
        if not server.started:
            server.should_exit = True
            self._error = f"Remote control could not listen on port {port}. See the engine log."
            raise RemoteError(self._error)
        with self._state_lock:
            self._server, self._thread, self._running = server, thread, True
            self._port, self._addresses, self._names = port, issued.addresses, issued.names
            self._started_at = _utc_now()
        if port != self.saved_port or not self.autostart_wanted:
            self._settings.data["remote_control_port"] = port
            self._settings.data["remote_control_autostart"] = True
            self._settings.save_sanitized()
        _log(f"listening on port {port} for {', '.join(issued.addresses) or 'no LAN address'}")
        return self.status()

    def stop(self, *, keep_autostart: bool = False) -> dict[str, Any]:
        with self._state_lock:
            server, thread = self._server, self._thread
            self._server, self._thread, self._running = None, None, False
            self._pairing = None
            self._started_at = None
        if server is not None:
            server.should_exit = True
        if thread is not None:
            # Safe to wait: a phone's request waiting for the request lock sees
            # `running` is False and gives up (see `_locked`).
            thread.join(5)
        if not keep_autostart:
            self._set_autostart(False)
        _log("stopped")
        return self.status()

    def new_pairing_code(self) -> dict[str, Any]:
        if not self._running:
            raise RemoteError("Turn remote control on first.")
        if len(self._devices()) >= MAX_DEVICES:
            raise RemoteError(f"{MAX_DEVICES} devices are paired already. Remove one first.")
        self._pairing = {
            "code": f"{secrets.randbelow(1_000_000):06d}",
            "expires": self.clock() + PAIRING_TTL_SECONDS,
            "attempts": 0,
        }
        return self.status()

    def revoke(self, device_id: str) -> dict[str, Any]:
        devices = self._devices()
        kept = [d for d in devices if str(d.get("deviceId")) != str(device_id)]
        if len(kept) == len(devices):
            raise RemoteError("That device is not paired with this computer.")
        self._save_devices(kept)
        self._last_seen.pop(str(device_id), None)
        return self.status()

    @staticmethod
    def _port_in_use(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.1)
            return sock.connect_ex(("127.0.0.1", int(port))) == 0

    def _live_pairing(self) -> dict[str, Any] | None:
        pairing = self._pairing
        if pairing is None:
            return None
        if self.clock() >= pairing["expires"] or pairing["attempts"] >= PAIRING_ATTEMPTS:
            self._pairing = None
            return None
        return pairing

    # -- phone side (server threads) ------------------------------------------

    def _locked(self, work: Callable[[], Any]) -> Any:
        """Run `work` holding the request lock, as the stdio loop does. Raises
        `TimeoutError` when the desktop stays busy, or remote control was
        turned off while waiting."""
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            if not self._running:
                raise TimeoutError("Remote control was turned off on the computer.")
            if self.request_lock.acquire(timeout=0.2):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Bridge on the computer is busy. Try again in a moment.")
        try:
            if not self._running:
                raise TimeoutError("Remote control was turned off on the computer.")
            return work()
        finally:
            self.request_lock.release()

    def pair(self, code: str, name: str) -> dict[str, Any]:
        """Trade a pairing code for a device token. Raises PermissionError for
        a wrong, used or expired code (each wrong guess counts)."""
        def work() -> dict[str, Any]:
            pairing = self._live_pairing()
            if pairing is None:
                raise PermissionError("There is no pairing code to use. Ask for one at the computer.")
            if not hmac.compare_digest(str(code or "").strip(), pairing["code"]):
                pairing["attempts"] += 1
                left = PAIRING_ATTEMPTS - pairing["attempts"]
                if left <= 0:
                    self._pairing = None
                    raise PermissionError("Wrong code. That code no longer works; ask for a new one.")
                raise PermissionError(f"Wrong code. {left} tries left.")
            self._pairing = None
            token = secrets.token_urlsafe(32)
            device = {
                "deviceId": uuid.uuid4().hex,
                "name": (" ".join(str(name or "").split()) or "Phone")[:60],
                "tokenSha256": _token_hash(token),
                "pairedAt": _utc_now(),
            }
            self._save_devices([*self._devices(), device])
            _log(f"paired {device['name']!r}")
            return {"token": token, "deviceId": device["deviceId"], "name": device["name"],
                    "computer": socket.gethostname()}

        return self._locked(work)

    def authenticate(self, authorization: str | None) -> dict[str, Any] | None:
        """The device a bearer token belongs to, or None. Read without the
        request lock: the device list is replaced whole, never edited."""
        if not authorization or not authorization.lower().startswith("bearer "):
            return None
        presented = _token_hash(authorization.split(" ", 1)[1].strip())
        for device in self._devices():
            if hmac.compare_digest(str(device.get("tokenSha256") or ""), presented):
                self._last_seen[str(device.get("deviceId"))] = _utc_now()
                return device
        return None

    def call(self, device: dict[str, Any], method: str, params: dict[str, Any]) -> dict[str, Any]:
        """One allowlisted request, run in the desktop's own session as the
        desktop's chosen user. Returns the stdio envelope."""
        request_id = f"remote-{uuid.uuid4().hex[:12]}"
        if method not in ALLOWED_METHODS:
            return EngineResponse.fail(request_id, "forbidden",
                                       f"'{method}' cannot be done from a phone.").to_dict()
        request = EngineRequest(id=request_id, method=method, params=dict(params or {}))

        def work() -> dict[str, Any]:
            response = self.engine.handle_request(request)
            if method in JOB_METHODS and response.success:
                self.engine.remote_jobs_changed()
            return response.to_dict()

        envelope = self._locked(work)
        if method in JOB_METHODS or method == "remote.navigate":
            _log(f"{device.get('name')!r}: {method} -> {'ok' if envelope.get('success') else 'refused'}")
        return envelope

    # -- the web app ----------------------------------------------------------

    def create_app(self) -> Any:
        from fastapi import FastAPI, HTTPException, Request
        from fastapi.responses import JSONResponse, PlainTextResponse, Response

        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        host = self

        @app.middleware("http")
        async def headers(request: Request, call_next: Any) -> Any:
            response = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
            response.headers.setdefault("X-Frame-Options", "DENY")
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            return response

        @app.get("/api/health")
        def health() -> dict[str, Any]:
            return {"ok": True, "app": "Bridge", "computer": socket.gethostname()}

        @app.post("/api/pair")
        async def pair(request: Request) -> Any:
            body = await request.json()
            if not isinstance(body, dict):
                raise HTTPException(400, "Send {code, name}.")
            try:
                return host.pair(str(body.get("code") or ""), str(body.get("name") or ""))
            except PermissionError as exc:
                return JSONResponse({"error": str(exc)}, status_code=403)
            except TimeoutError as exc:
                return JSONResponse({"error": str(exc)}, status_code=503)

        @app.post("/api/rpc")
        async def rpc(request: Request) -> Any:
            device = host.authenticate(request.headers.get("authorization"))
            if device is None:
                return JSONResponse({"error": "This phone is not paired, or was removed. Pair it again."},
                                    status_code=401)
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("method"), str):
                raise HTTPException(400, "Send {method, params}.")
            params = body.get("params") if isinstance(body.get("params"), dict) else {}
            try:
                # The engine call blocks; run it off the event loop.
                from starlette.concurrency import run_in_threadpool

                return await run_in_threadpool(host.call, device, body["method"], params)
            except TimeoutError as exc:
                return JSONResponse({"error": str(exc)}, status_code=503)

        @app.get("/ca.crt")
        def ca_certificate() -> Response:
            from tc_ai_bridge.remote_tls import LocalAuthority

            return Response(LocalAuthority(host.folder).cert_pem(), media_type="application/x-x509-ca-cert",
                            headers={"Content-Disposition": 'attachment; filename="bridge-remote-ca.crt"'})

        if (self.ui_dir / "index.html").is_file():
            from fastapi.staticfiles import StaticFiles

            # Mounted last, at "/", so the routes above win.
            app.mount("/", StaticFiles(directory=str(self.ui_dir), html=True), name="remote-ui")
        else:
            @app.get("/")
            def missing_ui() -> PlainTextResponse:
                return PlainTextResponse("Bridge remote control is on, but its web app was not built "
                                         "(npm run build:remote).", status_code=503)

        return app
