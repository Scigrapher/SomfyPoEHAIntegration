"""Somfy PoE client helpers.

This module provides synchronous and asynchronous Somfy PoE motor clients.
The clients log in to the motor, send JSON-RPC-style commands, and expose
convenience methods for motor state and settings.
"""

import time

import requests
import urllib3
import logging
import ssl
import asyncio
try:
    import aiohttp  # optional; only used for async client
    _HAS_AIOHTTP = True
except Exception:  # pragma: no cover - tests may not have aiohttp installed
    aiohttp = None
    _HAS_AIOHTTP = False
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

        # Avoid performing blocking SSL context setup in __init__ (lazy mount).
        # The actual adapter is mounted lazily before the first network call so
        # callers can instantiate this class from the event loop without
        # triggering blocking SSL operations.
        self._ssl_adapter_mounted = False

    def _ensure_ssl_adapter_mounted(self) -> None:
        """Mount a custom SSL adapter on the session if not already mounted.

        This performs SSLContext creation and urllib3 PoolManager setup which
        can do blocking work; it is executed lazily before the first network
        call instead of during __init__.
        """
        if self._ssl_adapter_mounted:
            return
        try:
            # Create an SSL context that allows unsafe legacy renegotiation when OpenSSL exposes the flag
            ctx = ssl.create_default_context()
            # Do not verify certificates by default (matching verify=False usage below)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE

            # OP_LEGACY_SERVER_CONNECT is available on newer OpenSSL builds
            if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
                ctx.options |= ssl.OP_LEGACY_SERVER_CONNECT

            class _SSLAdapter(HTTPAdapter):
                def __init__(self, ssl_context: ssl.SSLContext, **kwargs):
                    self._ssl_context = ssl_context
                    super().__init__(**kwargs)

                def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
                    # Pass our ssl_context to urllib3's PoolManager
                    self.poolmanager = PoolManager(num_pools=connections, maxsize=maxsize, block=block, ssl_context=self._ssl_context)

            adapter = _SSLAdapter(ctx)
            # Mount for all HTTPS to ensure our context is used
            self.session.mount("https://", adapter)
            logger.debug("Mounted custom SSL adapter with legacy renegotiation support (if available)")
        except Exception:
            # If anything goes wrong, fall back to default session (we still use verify=False)
            logger.exception("Failed to mount custom SSL adapter; continuing with default HTTPS handling")
        finally:
            # Ensure we don't repeatedly try to mount during normal operation.
            self._ssl_adapter_mounted = True


    def login(self) -> Dict[str, Any]:
        """Authenticate with the motor using the PIN.

        This POSTs form data 'password=<pin>' to the device root. On success the
        server should set a sessionId cookie which the requests.Session will
        keep for subsequent requests.
        """
        # Ensure the SSL adapter is mounted before issuing network requests.
        # This keeps __init__ non-blocking and performs the heavier SSL setup
        # only when a network operation is required.
        self._ensure_ssl_adapter_mounted()
        logger.info("Logging in to Somfy device at %s", self.base_url)
        try:
            resp = self.session.post(self.base_url, data={"password": self.pin}, verify=False, timeout=self.timeout)
        except requests.exceptions.RequestException as exc:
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
        """Build the JSON payload used for a Somfy RPC call."""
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
                # Ensure SSL adapter mounted before any POST; this is lazy to avoid
                # blocking work at import/instantiation time.
                self._ensure_ssl_adapter_mounted()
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
        """Return basic device information from the Somfy motor."""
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


class AsyncSomfyPoEMotor:
    """Async client for Somfy PoE motor using aiohttp.

    This provides the same logical API as SomfyPoEMotor but uses aiohttp and
    async/await so Home Assistant can call it without running blocking I/O in
    the event loop.
    """

    def __init__(self, ip_address: str, pin_code: str, timeout: float = 5.0):
        self.base_url = f"https://{ip_address}/"
        self.req_url = f"https://{ip_address}/req"
        self.pin = str(pin_code)
        self._session: Optional[aiohttp.ClientSession] = None
        self.msg_id = 0
        self.timeout = timeout
        self.logged_in = False

        self.headers = {
            "Content-Type": "application/json",
            "User-Agent": "Home Assistant Somfy PoE Motor integration",
        }

    async def _ensure_session(self) -> None:
        if self._session is None:
            # Create an aiohttp session without SSL verification to match
            # the previous behaviour (requests with verify=False). This avoids
            # creating an SSLContext that might call blocking functions.
            conn = aiohttp.TCPConnector(ssl=False)
            self._session = aiohttp.ClientSession(connector=conn, cookie_jar=aiohttp.CookieJar())

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None

    def _build_payload(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"method": method, "id": self.msg_id}
        if params is not None:
            payload["params"] = params
        self.msg_id += 1
        return payload

    async def login(self) -> Dict[str, Any]:
        await self._ensure_session()
        logger.info("Async login to Somfy device at %s", self.base_url)
        try:
            async with self._session.post(self.base_url, data={"password": self.pin}, timeout=self.timeout) as resp:
                text = await resp.text()
                if resp.status != 200:
                    logger.warning("Async login returned non-200 status: %s", resp.status)
                    self.logged_in = False
                    raise SomfyResponseError(f"login response status {resp.status}")

                # Check for sessionId cookie
                cookies = {k: v.value for k, v in resp.cookies.items()}
                if "sessionId" not in cookies:
                    logger.warning("Async login did not return sessionId cookie; cookies=%s", cookies)
                    self.logged_in = True
                else:
                    logger.debug("Obtained sessionId=%s", cookies.get("sessionId"))
                    self.logged_in = True
                return cookies
        except aiohttp.ClientError as exc:
            logger.exception("Async login request failed: %s", exc)
            raise SomfyNetworkError(f"login request failed: {exc}")

    async def rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self.logged_in:
            try:
                await self.login()
            except SomfyError:
                raise

        payload = self._build_payload(method, params)
        sent_id = payload.get("id")

        async def do_post():
            await self._ensure_session()
            try:
                logger.debug("Async POST %s payload=%s", self.req_url, payload)
                async with self._session.post(self.req_url, json=payload, headers=self.headers, timeout=self.timeout) as r:
                    return r
            except aiohttp.ClientError as exc:
                logger.exception("Async RPC request failed: %s", exc)
                raise SomfyNetworkError(f"request failed: {exc}")

        r = await do_post()

        if r.status != 200:
            logger.warning("Async RPC returned status %s, attempting re-login and retry", r.status)
            self.logged_in = False
            try:
                await self.login()
            except SomfyError as exc:
                raise SomfyResponseError(f"initial status {r.status}; re-login failed: {exc}")
            r = await do_post()

        try:
            data = await r.json()
        except Exception:
            text = await r.text()
            logger.exception("Async RPC response is not JSON: %s", text)
            raise SomfyJSONError(f"non-json response: {text}")

        if not isinstance(data, dict) or data.get("id") != sent_id:
            logger.error("Response id mismatch: sent=%s got=%s", sent_id, data.get("id") if isinstance(data, dict) else None)
            raise SomfyIDMismatchError({"sent": sent_id, "received": data.get("id") if isinstance(data, dict) else None, "raw": data})

        if data.get("result") is not True:
            logger.warning("Async RPC returned result!=True (%s). Attempting re-login and retry.", data.get("result"))
            self.logged_in = False
            try:
                await self.login()
            except SomfyError as exc:
                raise SomfyResultFalseError({"error": "re-login failed after bad result", "login_error": str(exc), "raw": data})

            payload = self._build_payload(method, params)
            sent_id = payload.get("id")
            r = await do_post()
            try:
                data = await r.json()
            except Exception:
                text = await r.text()
                logger.exception("Retry RPC response is not JSON: %s", text)
                raise SomfyJSONError(f"non-json response on retry: {text}")

            if data.get("id") != sent_id:
                raise SomfyIDMismatchError({"sent": sent_id, "received": data.get("id"), "raw": data})

            if data.get("result") is not True:
                raise SomfyResultFalseError({"error": "result false after retry", "raw": data})

        raw = data
        body = {k: v for k, v in raw.items() if k not in ("result", "id", "targetID")}
        return {"ok": True, "id": raw.get("id"), "target": raw.get("targetID"), "data": body, "raw": raw}

    # Convenience wrappers (async)
    async def status_info(self):
        res = await self.rpc("status.info")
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

    async def status_endlimit(self):
        res = await self.rpc("status.endlimit")
        return {"endlimits": res["data"].get("endlimits"), "raw": res["raw"]}

    async def status_ipv4(self):
        res = await self.rpc("status.ipv4")
        return {"ipv4": res["data"].get("ipv4"), "raw": res["raw"]}

    async def status_pct(self):
        res = await self.rpc("status.pct")
        return {"pct": res["data"].get("pct"), "raw": res["raw"]}

    async def status_position(self):
        res = await self.rpc("status.position")
        return {"position": res["data"].get("position"), "raw": res["raw"]}

    async def settings_backtofactory(self, value: str = "all", wink: bool = False):
        res = await self.rpc("settings.backtofactory", {"value": value, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    async def move_wink(self, priority: int = 0):
        res = await self.rpc("move.wink", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    async def settings_moverelative(self, direction: str, duration: int, type: str = "ms"):
        res = await self.rpc("settings.moverelative", {"direction": direction, "duration": duration, "type": type})
        return {"success": True, "raw": res["raw"]}

    async def move_stop(self, priority: Optional[int] = None):
        params = {"priority": priority} if priority is not None else None
        res = await self.rpc("move.stop", params)
        return {"success": True, "raw": res["raw"]}

    async def settings_direction(self, value: str = "standard", wink: bool = False):
        res = await self.rpc("settings.direction", {"value": value, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    async def status_direction(self):
        res = await self.rpc("status.direction")
        return {"direction": res["data"].get("direction"), "raw": res["raw"]}

    async def settings_endlimit(self, endlimit: str = "up", mode: str = "atcurrentposition", wink: bool = False):
        res = await self.rpc("settings.endlimit", {"endlimit": endlimit, "mode": mode, "wink": wink})
        return {"success": True, "raw": res["raw"]}

    async def settings_name(self, value: str):
        res = await self.rpc("settings.name", {"value": value})
        return {"success": True, "raw": res["raw"]}

    async def status_speeds_range(self):
        res = await self.rpc("status.speeds_range")
        return {"speeds_range": res["data"].get("speeds_range"), "raw": res["raw"]}

    async def status_speeds(self):
        res = await self.rpc("status.speeds")
        return {"speeds": res["data"].get("speeds"), "raw": res["raw"]}

    async def status_ramps_range(self):
        res = await self.rpc("status.ramps_range")
        return {"ramps_range": res["data"].get("ramps_range"), "raw": res["raw"]}

    async def status_ramps(self):
        res = await self.rpc("status.ramps")
        return {"ramps": res["data"].get("ramps"), "raw": res["raw"]}

    async def status_led(self):
        res = await self.rpc("status.led")
        return {"state": res["data"].get("state"), "raw": res["raw"]}

    async def security_get(self):
        res = await self.rpc("security.get")
        return {"key": res["data"].get("key"), "raw": res["raw"]}

    async def settings_speeds(self, up: int, down: int, slow: int):
        res = await self.rpc("settings.speeds", {"up": up, "down": down, "slow": slow})
        return {"success": True, "raw": res["raw"]}

    async def settings_ramps(self, softstartup: int, softstartdown: int, softstopup: int, softstopdown: int):
        res = await self.rpc("settings.ramps", {"softstartup": softstartup, "softstartdown": softstartdown, "softstopup": softstopup, "softstopdown": softstopdown})
        return {"success": True, "raw": res["raw"]}

    async def settings_led(self, state: bool):
        res = await self.rpc("settings.led", {"state": state})
        return {"success": True, "raw": res["raw"]}

    async def security_set(self, key: list):
        res = await self.rpc("security.set", {"key": key})
        return {"success": True, "raw": res["raw"]}

    async def group_get(self, index: int = -1):
        res = await self.rpc("group.get", {"index": index})
        return {"group": res["data"].get("group"), "raw": res["raw"]}

    async def group_set(self, index: int, name: str):
        res = await self.rpc("group.set", {"index": str(index), "name": name})
        return {"success": True, "raw": res["raw"]}

    async def status_diagnostics(self, counter: str):
        res = await self.rpc("status.diagnostics", {"counter": counter})
        return {"counter": res["data"].get("counter"), "raw": res["raw"]}

    async def move_down(self, priority: int = 0):
        res = await self.rpc("move.down", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    async def move_up(self, priority: int = 0):
        res = await self.rpc("move.up", {"priority": priority})
        return {"success": True, "raw": res["raw"]}

    async def move_to(self, position: int, priority: int = 0):
        res = await self.rpc("move.to", {"position": position, "priority": priority})
        return {"success": True, "raw": res["raw"]}

    async def wait_for_stopped(self, poll_interval: float = 0.5, timeout: Optional[float] = None) -> bool:
        start_time = asyncio.get_event_loop().time()
        while True:
            try:
                res = await self.status_position()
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

            if timeout is not None and (asyncio.get_event_loop().time() - start_time) >= timeout:
                logger.warning("wait_for_stopped timed out after %.1f seconds", timeout)
                return False

            await asyncio.sleep(poll_interval)


if __name__ == "__main__":
    # Example usage (will not run on import).
    # Replace the host and PIN with your own device values when testing locally.
    motor = SomfyPoEMotor(ip_address="192.168.1.100", pin_code="0000")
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
