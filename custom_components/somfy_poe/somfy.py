import time

import requests
import urllib3
import logging
import ssl
from typing import Optional, Any, Dict
from requests.adapters import HTTPAdapter
from urllib3.poolmanager import PoolManager

# Suppress insecure HTTPS warning for local self-signed certs
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)
if not logger.handlers:
    # Default basic configuration; users can configure logging as they wish
    logging.basicConfig(level=logging.INFO)


# Exceptions
class SomfyError(Exception):
    """Base exception for Somfy client errors."""


class SomfyNetworkError(SomfyError):
    """Raised for network/connection related failures."""


class SomfyResponseError(SomfyError):
    """Raised when HTTP status is not 200."""


class SomfyJSONError(SomfyError):
    """Raised when response body is not valid JSON."""


class SomfyIDMismatchError(SomfyError):
    """Raised when response id does not match request id."""


class SomfyResultFalseError(SomfyError):
    """Raised when device returns result != True after retry attempts."""


class SomfyAuthError(SomfyError):
    """Raised for login/authentication failures."""


class SomfyPoEMotor:
    """Client for Somfy PoE motor web API.

    This class logs in by POSTing the PIN to the device root (https://IP/) which
    returns a session cookie (sessionId). Subsequent RPC calls are POSTed to
    https://IP/req with JSON bodies like {"method": "move.up", "id": 1, ...}.

    The client will automatically login when necessary and retry one time when
    a request fails or the device returns a non-true `result` field.
    """

    def __init__(self, ip_address: str, pin_code: str, timeout: float = 5.0):
        self._ip_address = ip_address
        self.base_url = f"https://{ip_address}/"
        self.req_url = f"https://{ip_address}/req"
        self.pin = str(pin_code)
        self.session = requests.Session()
        self.msg_id = 0
        self.timeout = timeout
        self.logged_in = False

        # Headers used for JSON-RPC requests
        self.headers = {
            "Content-Type": "application/json",
            "User-Agent": "Home Assistant Somfy PoE Motor integration",
        }

        # Install an HTTPS adapter that relaxes legacy renegotiation if supported
        try:
            # Create an SSL context that allows unsafe legacy renegotiation when OpenSSL exposes the flag
            ctx = ssl.create_default_context()
            # Do not verify certificates by default (matching verify=False usage below)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

            # OP_LEGACY_SERVER_CONNECT is available on newer OpenSSL builds
            # Sometimes it's not exposed in the ssl module but is supported by OpenSSL (value 0x4)
            if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
                ctx.options |= ssl.OP_LEGACY_SERVER_CONNECT
            else:
                ctx.options |= 4

            # Attempt to set weak cipher level for old devices
            try:
                ctx.set_ciphers("ALL:@SECLEVEL=0")
            except ssl.SSLError:
                pass

            class _SSLAdapter(HTTPAdapter):
                def __init__(self, ssl_context: ssl.SSLContext, **kwargs):
                    self._ssl_context = ssl_context
                    super().__init__(**kwargs)

                def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
                    # Pass our ssl_context to urllib3's PoolManager
                    self.poolmanager = PoolManager(num_pools=connections, maxsize=maxsize, block=block, ssl_context=self._ssl_context)

                def cert_verify(self, conn, url, verify, cert):
                    # Override to prevent requests from attempting to modify SSL verification and resetting our context
                    pass

            adapter = _SSLAdapter(ctx)
            # Mount for all HTTPS to ensure our context is used
            self.session.mount("https://", adapter)
            logger.debug("Mounted custom SSL adapter with legacy renegotiation support")
        except Exception:
            # If anything goes wrong, fall back to default session (we still use verify=False)
            logger.exception("Failed to mount custom SSL adapter; continuing with default HTTPS handling")


    def login(self) -> Dict[str, Any]:
        """Authenticate with the motor using the PIN.

        This POSTs form data 'password=<pin>' to the device root. On success the
        server should set a sessionId cookie which the requests.Session will
        keep for subsequent requests.
        """
        logger.info("Logging in to Somfy device at %s", self.base_url)
        try:
            resp = self.session.post(self.base_url, data={"password": self.pin}, verify=False, timeout=self.timeout)
        except requests.exceptions.RequestException as exc:
            # Detect SSL errors that indicate the device requires legacy
            # renegotiation.
            msg = str(exc)
            is_ssl_error = "UNSAFE_LEGACY_RENEGOTIATION_DISABLED" in msg or isinstance(exc, requests.exceptions.SSLError)
            if is_ssl_error:
                logger.warning("HTTPS login failed due to SSL legacy renegotiation issue: %s", exc)
                # Attempt unencrypted HTTP fallback
                try:
                    logger.info("Operating system blocked legacy SSL renegotiation. Attempting pure HTTP fallback on port 80...")
                    self.base_url = f"http://{self._ip_address}/"
                    self.req_url = f"http://{self._ip_address}/req"
                    # Recreate session and retry login over HTTP
                    self.session = requests.Session()
                    resp = self.session.post(self.base_url, data={"password": self.pin}, verify=False, timeout=self.timeout)
                    if resp.status_code != 200:
                        raise SomfyNetworkError(f"HTTP fallback login returned non-200 status: {resp.status_code}")
                    self.logged_in = True
                    return self.session.cookies.get_dict()
                except Exception as e2:
                    logger.exception("HTTP fallback failed: %s", e2)
                    logger.error(
                        "The Somfy device requires legacy SSL renegotiation which is not enabled on this Python/OpenSSL build, "
                        "and HTTP fallback parsing also failed."
                    )
            else:
                logger.exception("Login request failed: %s", exc)
            raise SomfyNetworkError(f"login request failed: {exc}")

        if resp.status_code != 200:
            logger.warning("Login returned non-200 status: %s", resp.status_code)
            self.logged_in = False
            raise SomfyResponseError(f"login response status {resp.status_code}")

        # Check that a session cookie was set
        cookies = self.session.cookies.get_dict()
        if "sessionId" not in cookies:
            logger.warning("Login did not return sessionId cookie; cookies=%s", cookies)
            # Still mark logged_in True if server accepted but didn't set cookie
            self.logged_in = True
        else:
            logger.debug("Obtained sessionId=%s", cookies.get("sessionId"))
            self.logged_in = True

        return cookies

    def _build_payload(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"method": method, "id": self.msg_id}
        if params is not None:
            payload["params"] = params
        # increment id for next call
        self.msg_id += 1
        return payload

    def rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send a JSON-RPC-like request to the /req endpoint.

        If not logged in, attempt to login first. If the response is not HTTP 200
        or the parsed JSON contains result != True, the client will attempt to
        re-login once and retry the RPC.
        """
        # Ensure logged in (so session cookie is present)
        if not self.logged_in:
            try:
                self.login()
            except SomfyError:
                raise

        payload = self._build_payload(method, params)
        sent_id = payload.get("id")

        def do_post() -> requests.Response:
            try:
                logger.debug("POST %s payload=%s", self.req_url, payload)
                r = self.session.post(self.req_url, json=payload, headers=self.headers, verify=False, timeout=self.timeout)
                return r
            except requests.exceptions.RequestException as exc:
                logger.exception("RPC request failed: %s", exc)
                raise SomfyNetworkError(f"request failed: {exc}")

        # First attempt
        r = do_post()

        # If non-200, attempt re-login and retry once
        if r.status_code != 200:
            logger.warning("RPC returned status %s, attempting re-login and retry", r.status_code)
            self.logged_in = False
            try:
                self.login()
            except SomfyError as exc:
                raise SomfyResponseError(f"initial status {r.status_code}; re-login failed: {exc}")
            r = do_post()

        # try to decode JSON
        try:
            data = r.json()
        except ValueError:
            logger.exception("RPC response is not JSON: %s", r.text)
            raise SomfyJSONError(f"non-json response: {r.text}")

        # Validate id matches
        if not isinstance(data, dict) or data.get("id") != sent_id:
            logger.error("Response id mismatch: sent=%s got=%s", sent_id, data.get("id") if isinstance(data, dict) else None)
            raise SomfyIDMismatchError({"sent": sent_id, "received": data.get("id") if isinstance(data, dict) else None, "raw": data})

        # If device returned a result boolean and it's not True, attempt re-login and retry once
        if data.get("result") is not True:
            logger.warning("RPC returned result!=True (%s). Attempting re-login and retry.", data.get("result"))
            self.logged_in = False
            try:
                self.login()
            except SomfyError as exc:
                raise SomfyResultFalseError({"error": "re-login failed after bad result", "login_error": str(exc), "raw": data})

            # rebuild payload with a fresh id and retry
            payload = self._build_payload(method, params)
            sent_id = payload.get("id")
            r = do_post()
            try:
                data = r.json()
            except ValueError:
                logger.exception("Retry RPC response is not JSON: %s", r.text)
                raise SomfyJSONError(f"non-json response on retry: {r.text}")

            if data.get("id") != sent_id:
                raise SomfyIDMismatchError({"sent": sent_id, "received": data.get("id"), "raw": data})

            if data.get("result") is not True:
                raise SomfyResultFalseError({"error": "result false after retry", "raw": data})

        # Success: normalize returned data
        raw = data
        body = {k: v for k, v in raw.items() if k not in ("result", "id", "targetID")}
        return {"ok": True, "id": raw.get("id"), "target": raw.get("targetID"), "data": body, "raw": raw}

    # Convenience wrappers for methods observed in the HAR capture
    def status_info(self):
        res = self.rpc("status.info")
        info = res["data"].get("info", {}) if res.get("data") else {}
        return {
            "name": info.get("name"),
            "model": info.get("model"),
            "synergy_version": info.get("synergy_version"),
            "firmware": info.get("firmware"),
            "hardware": info.get("hardware"),
            "mac": info.get("mac"),
            "hostname": info.get("hostname"),
            "raw": res["raw"],
        }

    def status_endlimit(self):
        res = self.rpc("status.endlimit")
        return {"endlimits": res["data"].get("endlimits"), "raw": res["raw"]}

    def status_ipv4(self):
        res = self.rpc("status.ipv4")
        return {"ipv4": res["data"].get("ipv4"), "raw": res["raw"]}

    def status_pct(self):
        res = self.rpc("status.pct")
        return {"pct": res["data"].get("pct"), "raw": res["raw"]}

    def status_position(self):
        res = self.rpc("status.position")
        return {"position": res["data"].get("position"), "raw": res["raw"]}

    def settings_backtofactory(self, value: str = "all", wink: bool = False):
        res = self.rpc("settings.backtofactory", {"value": value, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    def move_wink(self, priority: int = 0):
        res = self.rpc("move.wink", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    def settings_moverelative(self, direction: str, duration: int, type: str = "ms"):
        res = self.rpc("settings.moverelative", {"direction": direction, "duration": duration, "type": type})
        return {"success": True, "raw": res["raw"]}

    def move_stop(self, priority: Optional[int] = None):
        params = {"priority": priority} if priority is not None else None
        res = self.rpc("move.stop", params)
        return {"success": True, "raw": res["raw"]}

    def settings_direction(self, value: str = "standard", wink: bool = False):
        res = self.rpc("settings.direction", {"value": value, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    def status_direction(self):
        res = self.rpc("status.direction")
        return {"direction": res["data"].get("direction"), "raw": res["raw"]}

    def settings_endlimit(self, endlimit: str = "up", mode: str = "atcurrentposition", wink: bool = False):
        res = self.rpc("settings.endlimit", {"endlimit": endlimit, "mode": mode, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    def settings_name(self, value: str):
        res = self.rpc("settings.name", {"value": value})
        return {"success": True, "raw": res["raw"]}

    def status_speeds_range(self):
        """
        Gets the range of speeds supported by the motor
        :return: "speeds_range":{"min":10.000,"max":28.000,"default":25.000,"default_slow":15.000}}
        """
        res = self.rpc("status.speeds_range")
        return {"speeds_range": res["data"].get("speeds_range"), "raw": res["raw"]}

    def status_speeds(self):
        res = self.rpc("status.speeds")
        return {"speeds": res["data"].get("speeds"), "raw": res["raw"]}

    def status_ramps_range(self):
        res = self.rpc("status.ramps_range")
        return {"ramps_range": res["data"].get("ramps_range"), "raw": res["raw"]}

    def status_ramps(self):
        res = self.rpc("status.ramps")
        return {"ramps": res["data"].get("ramps"), "raw": res["raw"]}

    def status_led(self):
        res = self.rpc("status.led")
        return {"state": res["data"].get("state"), "raw": res["raw"]}

    def security_get(self):
        res = self.rpc("security.get")
        return {"key": res["data"].get("key"), "raw": res["raw"]}

    def settings_speeds(self, up: int, down: int, slow: int):
        res = self.rpc("settings.speeds", {"up": up, "down": down, "slow": slow})
        return {"success": True, "raw": res["raw"]}

    def settings_ramps(self, softstartup: int, softstartdown: int, softstopup: int, softstopdown: int):
        res = self.rpc("settings.ramps", {"softstartup": softstartup, "softstartdown": softstartdown, "softstopup": softstopup, "softstopdown": softstopdown})
        return {"success": True, "raw": res["raw"]}

    def settings_led(self, state: bool):
        res = self.rpc("settings.led", {"state": state})
        return {"success": True, "raw": res["raw"]}

    def security_set(self, key: list):
        res = self.rpc("security.set", {"key": key})
        return {"success": True, "raw": res["raw"]}

    def group_get(self, index: int = -1):
        res = self.rpc("group.get", {"index": index})
        return {"group": res["data"].get("group"), "raw": res["raw"]}

    def group_set(self, index: int, name: str):
        res = self.rpc("group.set", {"index": str(index), "name": name})
        return {"success": True, "raw": res["raw"]}

    def status_diagnostics(self, counter: str):
        res = self.rpc("status.diagnostics", {"counter": counter})
        return {"counter": res["data"].get("counter"), "raw": res["raw"]}

    # Not sure what this does or that it does anything
    # def status_ip(self):
    #     return self.rpc("status.ip")

    def move_down(self, priority: int = 0):
        res = self.rpc("move.down", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    def move_up(self, priority: int = 0):
        res = self.rpc("move.up", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    def move_to(self, position: int, priority: int = 0):
        res = self.rpc("move.to", {"position": position, "priority": priority})
        return {"success": True, "raw": res["raw"]}

    def wait_for_stopped(self, poll_interval: float = 0.5, timeout: Optional[float] = None) -> bool:
        """Polls status.position until the motor status is "stopped"

        Returns True if the motor stopped within the timeout, False if the timeout was reached.
        """
        start_time = time.time()

        while True:
            try:
                res = self.status_position()
            except SomfyError as exc:
                logger.warning("Failed to get status.position: %s", exc)
                return False

            position = res.get("position")
            if position is None:
                logger.warning("status.position response missing 'position': %s", res)
                return False

            state = position.get("status")
            if state is None:
                logger.warning("status.position response missing 'status': %s", res)
                return False

            if state == "stopped":
                return True

            if timeout is not None and (time.time() - start_time) >= timeout:
                logger.warning("wait_for_stopped timed out after %.1f seconds", timeout)
                return False

            time.sleep(poll_interval)


if __name__ == "__main__":
    # Example usage (will not run on import)
    motor = SomfyPoEMotor(ip_address="192.168.21.124", pin_code="4808")
    print(motor.login())
    print(motor.status_info())
    print(motor.status_ipv4())

    motor.settings_speeds(up=10, down=10, slow=10)

    print(motor.move_wink())
    motor.wait_for_stopped()

    start = time.time()
    print(motor.move_to(0))
    print(f"Move 0 elapsed = {time.time() - start}")
    motor.wait_for_stopped()
    print(f"Move 0 final elapsed = {time.time() - start}")

    print(motor.move_to(100))
    start = time.time()
    print(f"Move 100 time = {time.time() - start}")
    motor.wait_for_stopped()
    print(f"Move 100 final elapsed = {time.time() - start}")

