"""#1: remote control -- a paired phone watches and drives the desktop session.

What is pinned here: the local CA is name-constrained and really validates
its server certificate over TLS; pairing is single-use, short-lived and
limited in guesses; a token is kept only as a hash and revoking it locks the
phone out; a phone can call nothing outside the allowlist; a phone's request
holds the same lock as the stdio loop; a job a phone starts tells the desktop
UI; "go to" is a navigation candidate with origin "remote"; and the stdio path
still imports no server code.
"""
from __future__ import annotations

import ast
import json
import os
import socket
import ssl
import threading
import time

import pytest
from cryptography import x509

from bridge_service import BridgeEngine
from greek_room_engine.protocol import EngineRequest, EngineResponse
from tc_ai_bridge.navigation import NavigationSyncCoordinator
from tc_ai_bridge.remote_tls import LocalAuthority, is_permitted_address
from tc_ai_bridge.secret_store import AppSettings

import remote_control
from remote_control import ALLOWED_METHODS, RemoteError, RemoteHost

from tests.support.paths import ENGINE_ROOT
from tests.support.projects import fixture_project  # noqa: F401


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _FakeEngine:
    """Just what RemoteHost touches: settings, the dispatcher and the jobs hook."""

    def __init__(self, tmp_path) -> None:
        self.settings = AppSettings(path=tmp_path / "settings.json")
        self.calls: list[str] = []
        self.jobs_changed = 0

    def handle_request(self, request: EngineRequest) -> EngineResponse:
        self.calls.append(request.method)
        assert request.session == "", "a phone acts in the desktop's own session"
        return EngineResponse.ok(request.id, result={"method": request.method})

    def remote_jobs_changed(self) -> None:
        self.jobs_changed += 1


def _host(tmp_path, engine=None, clock=None, lock=None) -> RemoteHost:
    host = RemoteHost(engine or _FakeEngine(tmp_path), lock or threading.Lock(), folder=tmp_path / "remote",
                      ui_dir=tmp_path / "no-ui", clock=clock or _Clock())
    host._running = True  # the server itself is exercised in the TLS test below
    return host


def _paired(host: RemoteHost) -> tuple[str, dict]:
    code = host.new_pairing_code()["pairing"]["code"]
    paired = host.pair(code, "Test phone")
    device = host.authenticate(f"Bearer {paired['token']}")
    assert device is not None
    return paired["token"], device


# -- the certificates ----------------------------------------------------------

def test_the_local_ca_is_name_constrained_to_private_addresses(tmp_path):
    authority = LocalAuthority(tmp_path / "remote")
    authority.ensure()
    ca = x509.load_pem_x509_certificate(authority.cert_path.read_bytes())
    constraints = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert constraints.critical is True
    permitted = {str(name.value) for name in constraints.value.permitted_subtrees}
    assert {"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "local", "localhost"} <= permitted
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length == 0
    # Made once: a second ensure keeps the same CA, so paired phones keep trusting it.
    first = authority.fingerprint()
    LocalAuthority(tmp_path / "remote").ensure()
    assert LocalAuthority(tmp_path / "remote").fingerprint() == first


def test_the_ca_key_is_never_a_plain_pem_on_windows(tmp_path):
    authority = LocalAuthority(tmp_path / "remote")
    authority.ensure()
    stored = authority.key_path.read_bytes()
    if os.name == "nt":
        assert stored.startswith(b"dpapi:") and b"PRIVATE KEY" not in stored
    else:
        assert b"PRIVATE KEY" in stored


def test_a_server_certificate_drops_a_public_address(tmp_path):
    issued = LocalAuthority(tmp_path / "remote").issue_server(["192.168.1.20", "8.8.8.8"], ["bridge-pc.local"])
    assert issued.addresses == ("192.168.1.20", "127.0.0.1")
    leaf = x509.load_pem_x509_certificate(issued.cert_pem)
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert {str(ip) for ip in san.get_values_for_type(x509.IPAddress)} == {"192.168.1.20", "127.0.0.1"}
    assert san.get_values_for_type(x509.DNSName) == ["bridge-pc.local"]
    assert not is_permitted_address("8.8.8.8") and is_permitted_address("10.1.2.3")


# -- pairing and tokens --------------------------------------------------------

def test_pairing_needs_a_live_code_and_counts_wrong_guesses(tmp_path):
    clock = _Clock()
    host = _host(tmp_path, clock=clock)
    with pytest.raises(PermissionError, match="no pairing code"):
        host.pair("123456", "phone")
    code = host.new_pairing_code()["pairing"]["code"]
    wrong = "000000" if code != "000000" else "111111"
    for left in (4, 3, 2, 1):
        with pytest.raises(PermissionError, match=f"{left} tries left"):
            host.pair(wrong, "phone")
    with pytest.raises(PermissionError, match="no longer works"):
        host.pair(wrong, "phone")
    # The right code is dead too once the guesses ran out.
    with pytest.raises(PermissionError, match="no pairing code"):
        host.pair(code, "phone")
    # And a code expires.
    code = host.new_pairing_code()["pairing"]["code"]
    clock.now += remote_control.PAIRING_TTL_SECONDS
    with pytest.raises(PermissionError, match="no pairing code"):
        host.pair(code, "phone")


def test_a_code_pairs_once_and_only_the_token_hash_is_kept(tmp_path):
    host = _host(tmp_path)
    code = host.new_pairing_code()["pairing"]["code"]
    paired = host.pair(code, "  Benz's   phone ")
    assert paired["name"] == "Benz's phone"
    with pytest.raises(PermissionError):
        host.pair(code, "second phone")
    stored = json.dumps(host.engine.settings.data["remote_devices"])
    assert paired["token"] not in stored and "tokenSha256" in stored
    # The devices survive a restart of the engine (a fresh AppSettings).
    reread = AppSettings(path=tmp_path / "settings.json")
    assert [d["name"] for d in reread.data["remote_devices"]] == ["Benz's phone"]


def test_revoking_a_device_locks_its_token_out(tmp_path):
    host = _host(tmp_path)
    token, device = _paired(host)
    assert [d["name"] for d in host.status()["devices"]] == ["Test phone"]
    host.revoke(device["deviceId"])
    assert host.authenticate(f"Bearer {token}") is None
    assert host.status()["devices"] == []
    with pytest.raises(RemoteError):
        host.revoke(device["deviceId"])
    assert host.authenticate(None) is None and host.authenticate("Basic abc") is None


def test_no_pairing_code_while_remote_control_is_off(tmp_path):
    host = _host(tmp_path)
    host._running = False
    with pytest.raises(RemoteError, match="on first"):
        host.new_pairing_code()


# -- what a phone may call -----------------------------------------------------

def test_a_phone_cannot_call_outside_the_allowlist(tmp_path):
    host = _host(tmp_path)
    _, device = _paired(host)
    for method in ("verse.edit", "remote.start", "remote.pairingCode", "remote.revokeDevice", "project.open",
                   "proofreading.decide", "heading.edit", "settings.save"):
        refused = host.call(device, method, {})
        assert refused["success"] is False and refused["error"]["code"] == "forbidden", method
    assert host.engine.calls == []


def test_the_allowlist_holds_no_writer():
    # Every name on it is a read, a job control, or navigation. A method that
    # edits text or records a decision must never be added in passing.
    for method in ALLOWED_METHODS:
        assert method == "ping" or method.startswith(("remote.state", "remote.navigate", "collection.",
                                                      "proofreading.")), method
        assert not any(word in method for word in ("edit", "decide", "apply", "save", "delete", "set")), method
    assert {"remote.start", "remote.stop", "remote.pairingCode", "remote.revokeDevice",
            "remote.status"}.isdisjoint(ALLOWED_METHODS)


def test_a_job_control_tells_the_desktop_ui(tmp_path):
    host = _host(tmp_path)
    _, device = _paired(host)
    assert host.call(device, "collection.qaStatus", {})["success"] is True
    assert host.engine.jobs_changed == 0
    assert host.call(device, "collection.runChecks", {})["success"] is True
    assert host.engine.jobs_changed == 1
    assert host.engine.calls == ["collection.qaStatus", "collection.runChecks"]


def test_a_phone_waits_for_the_desktops_request_and_gives_up(tmp_path, monkeypatch):
    lock = threading.Lock()
    host = _host(tmp_path, lock=lock)
    _, device = _paired(host)
    monkeypatch.setattr(remote_control, "LOCK_TIMEOUT_SECONDS", 0.5)
    with lock:  # the stdio loop is inside a request
        started = time.monotonic()
        with pytest.raises(TimeoutError, match="busy"):
            host.call(device, "ping", {})
        assert time.monotonic() - started >= 0.4
    assert host.engine.calls == []
    # Turned off while waiting: it stops waiting at once.
    with lock:
        host._running = False
        with pytest.raises(TimeoutError, match="turned off"):
            host.call(device, "ping", {})


# -- the HTTP surface (no TLS: the app object itself) --------------------------

def test_the_http_api_pairs_and_answers_with_the_stdio_envelope(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    host = _host(tmp_path)
    client = TestClient(host.create_app())
    assert client.get("/api/health").json()["ok"] is True
    assert client.post("/api/rpc", json={"method": "ping"}).status_code == 401
    code = host.new_pairing_code()["pairing"]["code"]
    bad = client.post("/api/pair", json={"code": "x", "name": "p"})
    assert bad.status_code == 403
    token = client.post("/api/pair", json={"code": code, "name": "p"}).json()["token"]
    auth = {"Authorization": f"Bearer {token}"}
    ok = client.post("/api/rpc", json={"method": "ping", "params": {}}, headers=auth)
    assert ok.status_code == 200 and ok.json()["success"] is True
    assert ok.headers["cache-control"] == "no-store"
    forbidden = client.post("/api/rpc", json={"method": "verse.edit", "params": {}}, headers=auth).json()
    assert forbidden["error"]["code"] == "forbidden"
    ca = client.get("/ca.crt")
    assert ca.status_code == 200 and b"BEGIN CERTIFICATE" in ca.content
    assert client.get("/").status_code == 503  # no built UI in this test


# -- navigation ----------------------------------------------------------------

def _coordinator() -> NavigationSyncCoordinator:
    return NavigationSyncCoordinator(paratext_client=lambda: None, logos_client=lambda: None)


def test_a_phone_navigation_is_a_remote_candidate():
    nav = _coordinator()
    with pytest.raises(ValueError, match="off"):
        nav.request_remote("MAT 5:3")
    state = nav.set_remote(True)
    assert state["remote"] == {"enabled": True, "jobsSeq": 0}
    assert state["enabled"] is False, "remote control is not a connector: no ownership, no probe"
    with pytest.raises(ValueError, match="reference"):
        nav.request_remote("somewhere")
    candidate = nav.request_remote("mat 5:3")["candidate"]
    assert candidate["origin"] == "remote" and candidate["reference"] == "MAT 5:3"
    accepted = nav.resolve(candidate["requestId"], accepted=True, bridge_reference="MAT 5:3")
    assert accepted["candidate"] is None and accepted["currentReference"] == "MAT 5:3"
    # Turning it off drops an unresolved request.
    nav.request_remote("MAT 6:1")
    assert nav.set_remote(False)["candidate"] is None
    nav.bump_remote_jobs()
    assert nav.snapshot(schedule_probe=False)["remote"]["jobsSeq"] == 1


def test_the_engine_reports_the_open_book_and_takes_a_go_to(tmp_path, fixture_project):
    engine = BridgeEngine(settings=AppSettings(path=tmp_path / "settings.json"))
    call = lambda method, params=None: engine.handle_request(  # noqa: E731
        EngineRequest(id="t", method=method, params=params or {})).to_dict()
    assert call("remote.status")["result"]["state"] == "unavailable"
    assert call("remote.start")["error"]["message"] == "Remote control is not available in this copy of Bridge."
    assert call("remote.navigate", {"reference": "RUT 1:1"})["success"] is False  # nothing open
    assert call("project.open", {"path": str(fixture_project), "awaitSemantic": True})["success"]
    state = call("remote.state")["result"]
    assert state["project"]["bookId"].upper() == "RUT" and "1" in state["project"]["chapters"]
    assert state["pendingNavigation"] is None
    engine._navigation.set_remote(True)
    moved = call("remote.navigate", {"reference": "RUT 1:2"})["result"]
    assert moved["pendingNavigation"]["reference"] == "RUT 1:2"
    assert call("navigation.poll")["result"]["candidate"]["origin"] == "remote"
    engine.remote_jobs_changed()
    assert call("navigation.status")["result"]["remote"]["jobsSeq"] == 1


# -- the real server, over TLS -------------------------------------------------

def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.slow
def test_the_server_starts_over_tls_that_validates_against_the_local_ca(tmp_path):
    pytest.importorskip("uvicorn")
    httpx = pytest.importorskip("httpx")
    host = RemoteHost(_FakeEngine(tmp_path), threading.Lock(), folder=tmp_path / "remote",
                      ui_dir=tmp_path / "no-ui", host="127.0.0.1")
    port = _free_port()
    status = host.start(port)
    try:
        assert status["state"] == "running" and status["port"] == port and status["autostart"] is True
        assert not list((tmp_path / "remote").glob("server-*.key")), "the server key is not left on disk"
        # Python's ssl (OpenSSL) checks the chain, the name constraints and the
        # SAN: this is the check a phone makes once it trusts the CA.
        context = ssl.create_default_context(cafile=str(host.folder / "ca.crt"))
        with httpx.Client(verify=context) as client:
            assert client.get(f"https://127.0.0.1:{port}/api/health").json()["ok"] is True
            assert client.get(f"https://localhost:{port}/api/health").json()["ok"] is True
        with pytest.raises(httpx.ConnectError):
            httpx.get(f"https://127.0.0.1:{port}/api/health")  # the system store does not know this CA
        with pytest.raises(RemoteError, match="already on"):
            host.start(port)
    finally:
        stopped = host.stop()
    assert stopped["state"] == "stopped" and stopped["autostart"] is False
    assert not RemoteHost._port_in_use(port)


# -- the import boundary -------------------------------------------------------

def _imports(relative: str) -> set[str]:
    tree = ast.parse((ENGINE_ROOT / relative).read_text(encoding="utf-8"))
    return {
        alias.name.split(".")[0] for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(name=node.module or "")])
    }


def test_only_main_imports_remote_control_and_the_freeze_names_it():
    for name in ("bridge_service.py", "greek_room_engine/transport/stdio_transport.py"):
        assert "remote_control" not in _imports(name), name
    assert "remote_control" in _imports("main.py")
    spec = ast.parse((ENGINE_ROOT / "bridge-engine.spec").read_text(encoding="utf-8"))
    hidden = next(ast.literal_eval(kw.value) for node in ast.walk(spec)
                  if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Analysis"
                  for kw in node.keywords if kw.arg == "hiddenimports")
    assert {"remote_control", "tc_ai_bridge.remote_tls"} <= set(hidden)
