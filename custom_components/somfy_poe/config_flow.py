from __future__ import annotations

"""Config flow for the Somfy PoE integration.

This module handles user setup and zeroconf discovery of Somfy PoE motors.
It validates the device IP and PIN and creates the Home Assistant config entry.
"""

import asyncio
import ipaddress
import logging
import ssl

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant

try:
    from homeassistant.core import callback
except ImportError:
    def callback(func):
        return func

from .const import DOMAIN, DEFAULT_SCAN_INTERVAL, CONF_SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

_SOMFY_ZEROCONF_NAME = "synergy service._somfy._udp.local"


def _is_matching_somfy_service(service_name: str | None) -> bool:
    """Return True if the Zeroconf service name matches Somfy Synergy.

    Home Assistant may discover many Zeroconf services; this filters only the
    Somfy service name used by the motor.
    """
    if not isinstance(service_name, str):
        return False
    normalized = service_name.strip().lower().rstrip(".")
    return normalized == _SOMFY_ZEROCONF_NAME


def _extract_discovered_ip(discovery_info: object) -> str | None:
    """Extract the first valid IP address from zeroconf discovery info."""
    candidate = getattr(discovery_info, "ip_address", None)
    if candidate is not None:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass

    candidates = getattr(discovery_info, "ip_addresses", None)
    if candidates:
        for value in candidates:
            try:
                return str(ipaddress.ip_address(value))
            except ValueError:
                continue
    return None


async def _async_has_ssl_server(ip: str, port: int = 443, timeout: float = 3.0) -> bool:
    """Probe the target address to confirm an SSL server is available.

    The Zeroconf discovery flow only proceeds if the Somfy device is reachable
    on the expected HTTPS port.
    """
    _LOGGER.debug("Probing SSL server at %s:%s with timeout=%s", ip, port, timeout)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host=ip, port=port, ssl=context, server_hostname=None),
            timeout=timeout,
        )
        _ = reader
        writer.close()
        await writer.wait_closed()
        _LOGGER.debug("SSL probe succeeded for %s:%s", ip, port)
        return True
    except Exception as exc:
        _LOGGER.debug("SSL probe failed for %s:%s: %s", ip, port, exc)
        return False


class SomfyPoEConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    CONNECTION_CLASS = config_entries.CONN_CLASS_LOCAL_PUSH
    _discovered_ip: str | None = None

    async def _async_validate_and_create_entry(self, ip: str, pin: str):
        """Validate device IP/PIN and return a config entry on success."""
        errors = {}
        _LOGGER.debug("Validating Somfy device for config entry creation: ip=%s", ip)

        try:
            # Basic IP validation to catch obvious input errors early
            ipaddress.ip_address(ip)
        except ValueError:
            errors["ip"] = "invalid_ip"
            return None, errors

        # validate by creating a client and requesting status. Instantiate
        # the client inside the executor as well to avoid any blocking
        # initialization on the event loop.
        try:
            # Prefer async client if available
            from . import somfy as somfymod

            if getattr(somfymod, "_HAS_AIOHTTP", False) and hasattr(somfymod, "AsyncSomfyPoEMotor"):
                motor = somfymod.AsyncSomfyPoEMotor(ip_address=ip, pin_code=pin)
                info = await motor.status_info()
            else:
                # Fallback to sync client in executor
                from .somfy import SomfyPoEMotor

                motor = await self.hass.async_add_executor_job(SomfyPoEMotor, ip, pin)
                info = await self.hass.async_add_executor_job(motor.status_info)

            unique_id = info.get("mac") if info and isinstance(info, dict) else None
            if not unique_id:
                _LOGGER.debug("Somfy validation response missing MAC address: info=%s", info)
                errors["base"] = "unknown"
                return None, errors

            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()
            _LOGGER.debug("Using Somfy MAC as unique_id: %s", unique_id)

            result = self.async_create_entry(
                title=info.get("name") or ip,
                data={"ip": ip, "pin": pin},
                options={CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL},
            )
            return result, errors
        except Exception as exc:  # Map known errors where possible
            # Import common exceptions from somfy module if present
            try:
                from .somfy import SomfyAuthError, SomfyNetworkError, SomfyError
            except Exception:
                SomfyAuthError = SomfyNetworkError = SomfyError = Exception

            if isinstance(exc, SomfyAuthError):
                errors["base"] = "invalid_auth"
            elif isinstance(exc, SomfyNetworkError):
                errors["base"] = "cannot_connect"
            elif isinstance(exc, SomfyError):
                _LOGGER.exception("Somfy client error while validating connection")
                errors["base"] = "unknown"
            else:
                _LOGGER.exception("Unexpected error while validating Somfy motor: %s", exc)
                errors["base"] = "unknown"
        except Exception:  # fallback for unexpected errors
            _LOGGER.exception("Unexpected error while validating Somfy motor")
            errors["base"] = "unknown"

        return None, errors

    async def async_step_user(self, user_input=None):
        """Handle the user setup step from the integration UI."""
        errors = {}
        if user_input is not None:
            ip = user_input["ip"]
            pin = user_input["pin"]
            result, errors = await self._async_validate_and_create_entry(ip, pin)
            if result is not None:
                return result

        data_schema = vol.Schema({"ip": str, "pin": str})
        return self.async_show_form(step_id="user", data_schema=data_schema, errors=errors)

    async def async_step_zeroconf(self, discovery_info):
        """Handle discovery via Home Assistant Zeroconf."""
        service_name = getattr(discovery_info, "name", None)
        _LOGGER.debug("Zeroconf discovery received: name=%s", service_name)

        if not _is_matching_somfy_service(service_name):
            _LOGGER.debug("Ignoring zeroconf discovery due to unmatched service name: %s", service_name)
            return self.async_abort(reason="not_somfy_service")

        discovered_ip = _extract_discovered_ip(discovery_info)
        if discovered_ip is None:
            _LOGGER.debug("Aborting zeroconf discovery: no valid IP in discovery payload")
            return self.async_abort(reason="no_ip_address")

        _LOGGER.debug("Zeroconf discovery matched Somfy service with IP: %s", discovered_ip)

        # Delay unique_id assignment until credentials are validated so it is
        # always based on the device MAC rather than the discovered IP.
        _LOGGER.debug("Deferring unique_id assignment until PIN validation to use device MAC")

        if not await _async_has_ssl_server(discovered_ip, 443):
            _LOGGER.debug("Aborting zeroconf discovery for %s: SSL not reachable on port 443", discovered_ip)
            return self.async_abort(reason="no_ssl_on_443")

        self._discovered_ip = discovered_ip
        _LOGGER.debug("Proceeding to zeroconf confirmation for discovered IP: %s", discovered_ip)
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input=None):
        """Confirm a discovered device and request the PIN from the user."""
        if self._discovered_ip is None:
            _LOGGER.debug("Zeroconf confirm aborted: discovered IP missing from flow state")
            return self.async_abort(reason="no_ip_address")

        errors = {}
        if user_input is not None:
            _LOGGER.debug("Zeroconf confirm submitted for discovered IP: %s", self._discovered_ip)
            pin = user_input["pin"]
            result, errors = await self._async_validate_and_create_entry(self._discovered_ip, pin)
            if result is not None:
                _LOGGER.debug("Zeroconf confirmation succeeded for discovered IP: %s", self._discovered_ip)
                return result

        _LOGGER.debug("Showing zeroconf confirmation form for discovered IP: %s", self._discovered_ip)
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({"pin": str}),
            errors=errors,
            description_placeholders={"ip": self._discovered_ip},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow handler for the integration."""
        from .options_flow import OptionsFlowHandler
        return OptionsFlowHandler(config_entry)

