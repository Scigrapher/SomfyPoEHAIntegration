import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
# ThreadingMixIn is not required; ThreadingHTTPServer is used instead
from typing import Any, Dict, List, Optional

import pytest

from somfy import (
    SomfyPoEMotor,
    SomfyNetworkError,
    SomfyResponseError,
    SomfyJSONError,
    SomfyIDMismatchError,
    SomfyResultFalseError,
)


class MockHandler(BaseHTTPRequestHandler):
    # These lists will be populated by tests. Each entry is a dict describing the response.
    # login_responses: list of {status: int, headers: Dict[str,str], body: str}
    # req_responses: same shape but used for POST /req
    login_responses: List[Dict[str, Any]] = []
    req_responses: List[Dict[str, Any]] = []

    def _pop_response(self, lst: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not lst:
            # default: 200 OK with simple json acknowledging
            return {"status": 200, "headers": {}, "body": json.dumps({"id": 0, "result": True})}
        return lst.pop(0)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        path = self.path

        if path == "/":
            resp = self._pop_response(MockHandler.login_responses)
        else:
            resp = self._pop_response(MockHandler.req_responses)

        # If the response instructs to close connection abruptly, do that
        if resp.get("close", False):
            # close connection without sending data
            try:
                self.connection.shutdown(2)
            except Exception:
                pass
            finally:
                self.finish()
            return

        status = resp.get("status", 200)
        headers = resp.get("headers", {})
        body_text = resp.get("body", "")

        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        if body_text:
            if isinstance(body_text, str):
                body_bytes = body_text.encode("utf-8")
            else:
                body_bytes = body_text
            self.send_header("Content-Length", str(len(body_bytes)))
        else:
            body_bytes = b""
            self.send_header("Content-Length", "0")
        self.end_headers()
        if body_bytes:
            self.wfile.write(body_bytes)

    def log_message(self, format: str, *args) -> None:  # suppress logging in tests
        return


class MockServer:
    def __init__(self):
        # port 0 means choose an arbitrary unused port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.port: Optional[int] = None

    def start(self):
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        self.port = self._httpd.server_address[1]

        def serve():
            with self._httpd:
                self._httpd.serve_forever()

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        # small sleep to ensure server is listening
        time.sleep(0.01)

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self.thread:
            self.thread.join(timeout=1)

    @property
    def base_url(self) -> str:
        assert self.port is not None
        return f"http://127.0.0.1:{self.port}/"

    @property
    def req_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/req"


@pytest.fixture(autouse=True)
def clear_mock_handlers():
    # ensure handlers are cleared between tests
    MockHandler.login_responses = []
    MockHandler.req_responses = []
    yield
    MockHandler.login_responses = []
    MockHandler.req_responses = []


def make_motor(server: MockServer, pin: str = "0000", timeout: float = 1.0) -> SomfyPoEMotor:
    m = SomfyPoEMotor(ip_address=f"127.0.0.1:{server.port}", pin_code=pin, timeout=timeout)
    # Override urls to use http (our mock server)
    m.base_url = server.base_url
    m.req_url = server.req_url
    return m


def test_login_sets_session_cookie():
    server = MockServer()
    server.start()
    try:
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=abc; Path=/"}, "body": ""})
        motor = make_motor(server)
        cookies = motor.login()
        assert motor.logged_in is True
        assert "sessionId" in cookies or motor.session.cookies.get("sessionId") == "abc"
    finally:
        server.stop()


def test_login_no_cookie_still_logged_in():
    server = MockServer()
    server.start()
    try:
        MockHandler.login_responses.append({"status": 200, "headers": {}, "body": ""})
        motor = make_motor(server)
        cookies = motor.login()
        assert motor.logged_in is True
    finally:
        server.stop()


def test_login_non200_raises_response_error():
    server = MockServer()
    server.start()
    try:
        MockHandler.login_responses.append({"status": 401, "headers": {}, "body": "Unauthorized"})
        motor = make_motor(server)
        with pytest.raises(SomfyResponseError):
            motor.login()
    finally:
        server.stop()


def test_rpc_non200_triggers_relogin_and_retry_success():
    server = MockServer()
    server.start()
    try:
        # First /req returns 500
        MockHandler.req_responses.append({"status": 500, "headers": {}, "body": "Server Error"})
        # login for retry succeeds
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=xyz"}, "body": ""})
        # retried /req returns success json
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 0, "result": True, "info": {"name": "m"}})})

        motor = make_motor(server)
        # Ensure logged_in True so rpc doesn't try to login initially (we want to test non-200 path)
        motor.logged_in = True
        res = motor.rpc("status.info")
        assert res["ok"] is True
        assert res["raw"]["result"] is True
    finally:
        server.stop()


def test_rpc_nonjson_raises_json_error():
    server = MockServer()
    server.start()
    try:
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "text/plain"}, "body": "this is not json"})
        motor = make_motor(server)
        motor.logged_in = True
        with pytest.raises(SomfyJSONError):
            motor.rpc("status.info")
    finally:
        server.stop()


def test_rpc_id_mismatch_raises():
    server = MockServer()
    server.start()
    try:
        # return a json with different id
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 999, "result": True})})
        motor = make_motor(server)
        motor.logged_in = True
        with pytest.raises(SomfyIDMismatchError):
            motor.rpc("status.info")
    finally:
        server.stop()


def test_rpc_result_false_then_retry_success():
    server = MockServer()
    server.start()
    try:
        # First /req returns result False (but id will match)
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 0, "result": False, "error": "busy"})})
        # login for retry succeeds
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=retry"}, "body": ""})
        # retried /req returns success with a new id (rpc rebuilds and increments msg_id)
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 1, "result": True, "info": {"name": "ok"}})})

        motor = make_motor(server)
        motor.logged_in = True
        res = motor.rpc("status.info")
        assert res["ok"] is True
        assert res["data"].get("info", {}).get("name") == "ok"
    finally:
        server.stop()


def test_rpc_result_false_then_retry_fails_raises():
    server = MockServer()
    server.start()
    try:
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 0, "result": False})})
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=1"}, "body": ""})
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"id": 1, "result": False})})

        motor = make_motor(server)
        motor.logged_in = True
        with pytest.raises(SomfyResultFalseError):
            motor.rpc("status.info")
    finally:
        server.stop()


def test_network_error_raises_somfy_network_error():
    # Do not start server -> connection error
    server = MockServer()
    # server.start() intentionally not called
    motor = SomfyPoEMotor(ip_address=f"127.0.0.1:12345", pin_code="0000", timeout=0.1)
    # override urls to point to a non-listening port
    motor.base_url = "http://127.0.0.1:54321/"
    motor.req_url = "http://127.0.0.1:54321/req"
    with pytest.raises(SomfyNetworkError):
        motor.login()


def test_status_info_wrapper_parses_data():
    server = MockServer()
    server.start()
    try:
        payload = {"id": 0, "result": True, "info": {"name": "alpha", "model": "X1"}}
        MockHandler.req_responses.append({"status": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload)})
        # ensure login done
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=1"}, "body": ""})
        motor = make_motor(server)
        res = motor.status_info()
        assert res["name"] == "alpha"
        assert res["model"] == "X1"
    finally:
        server.stop()


def test_wait_for_stopped_polls_until_stopped():
    server = MockServer()
    server.start()
    try:
        # first status.position returns moving, then stopped
        MockHandler.req_responses.append({"status": 200, "body": json.dumps({"id": 0, "result": True, "position": {"status": "moving"}})})
        MockHandler.req_responses.append({"status": 200, "body": json.dumps({"id": 1, "result": True, "position": {"status": "stopped"}})})
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=1"}, "body": ""})
        motor = make_motor(server)
        ok = motor.wait_for_stopped(poll_interval=0.01, timeout=1.0)
        assert ok is True
    finally:
        server.stop()


def test_wait_for_stopped_times_out():
    server = MockServer()
    server.start()
    try:
        # always moving
        for _ in range(10):
            MockHandler.req_responses.append({"status": 200, "body": json.dumps({"id": 0, "result": True, "position": {"status": "moving"}})})
        MockHandler.login_responses.append({"status": 200, "headers": {"Set-Cookie": "sessionId=1"}, "body": ""})
        motor = make_motor(server)
        ok = motor.wait_for_stopped(poll_interval=0.01, timeout=0.05)
        assert ok is False
    finally:
        server.stop()


