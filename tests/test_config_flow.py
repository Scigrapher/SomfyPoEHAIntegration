import asyncio
import types
import importlib
import sys

# Create minimal homeassistant stubs so config_flow can import
core_mod = types.ModuleType("homeassistant.core")
setattr(core_mod, "HomeAssistant", object)
cfg_mod = types.ModuleType("homeassistant.config_entries")
setattr(cfg_mod, "CONN_CLASS_LOCAL_PUSH", "local_push")
setattr(cfg_mod, "ConfigEntry", object)
class _CFBase:
    def __init_subclass__(cls, **kwargs):
        # accept keyword args like 'domain'
        return super().__init_subclass__()

setattr(cfg_mod, "ConfigFlow", _CFBase)
sys.modules["homeassistant"] = types.ModuleType("homeassistant")
sys.modules["homeassistant.core"] = core_mod
sys.modules["homeassistant.config_entries"] = cfg_mod
helpers_mod = types.ModuleType("homeassistant.helpers")
sys.modules["homeassistant.helpers"] = helpers_mod
devreg = types.ModuleType("homeassistant.helpers.device_registry")
setattr(devreg, "async_get", lambda hass: None)
sys.modules["homeassistant.helpers.device_registry"] = devreg

entreg = types.ModuleType("homeassistant.helpers.entity_registry")
setattr(entreg, "async_get", lambda hass: None)
sys.modules["homeassistant.helpers.entity_registry"] = entreg

setattr(helpers_mod, "entity_registry", entreg)
setattr(helpers_mod, "device_registry", devreg)

updcoord = types.ModuleType("homeassistant.helpers.update_coordinator")
setattr(updcoord, "DataUpdateCoordinator", object)
setattr(updcoord, "UpdateFailed", Exception)
sys.modules["homeassistant.helpers.update_coordinator"] = updcoord

# Provide a minimal voluptuous shim for test environment
vol_mod = types.ModuleType("voluptuous")
setattr(vol_mod, "Schema", lambda s: (lambda data: data))
setattr(vol_mod, "Optional", lambda k, default=None: k)
setattr(vol_mod, "Required", lambda k: k)
setattr(vol_mod, "Any", lambda *args: (lambda v: v))
sys.modules["voluptuous"] = vol_mod

from custom_components.somfy_poe import config_flow


class FakeHA:
    async def async_add_executor_job(self, func, *args, **kwargs):
        return func(*args, **kwargs)


class MockMotor:
    def __init__(self, ip_address, pin_code, timeout=5.0):
        pass

    def status_info(self):
        return {"name": "TestMotor", "mac": "AA:BB:CC:DD", "hostname": "tmotor"}


class DiscoveryInfo:
    def __init__(self, name, ip_address=None, ip_addresses=None):
        self.name = name
        self.ip_address = ip_address
        self.ip_addresses = ip_addresses


def _attach_flow_helpers(flow):
    async def _set_uid(uid):
        flow._unique_id = uid

    def _abort_if_configured():
        return None

    def _create_entry(title=None, data=None, options=None):
        return {"type": "create_entry", "title": title, "data": data, "options": options}

    def _show_form(step_id="user", data_schema=None, errors=None, description_placeholders=None):
        return {
            "type": "form",
            "step_id": step_id,
            "errors": errors,
            "description_placeholders": description_placeholders,
        }

    def _abort(reason=None):
        return {"type": "abort", "reason": reason}

    flow.async_set_unique_id = _set_uid
    flow._abort_if_unique_id_configured = _abort_if_configured
    flow.async_create_entry = _create_entry
    flow.async_show_form = _show_form
    flow.async_abort = _abort


def test_config_flow_creates_entry():
    flow = config_flow.SomfyPoEConfigFlow()
    hass = FakeHA()
    flow.hass = hass
    # monkeypatch SomfyPoEMotor in config_flow to use MockMotor
    # Ensure the vendored somfy module used by the flow returns our MockMotor
    somfy_mod = importlib.import_module("custom_components.somfy_poe.somfy")
    orig = getattr(somfy_mod, "SomfyPoEMotor", None)
    somfy_mod.SomfyPoEMotor = MockMotor

    _attach_flow_helpers(flow)

    coro = flow.async_step_user({"ip": "127.0.0.1", "pin": "0000"})
    res = asyncio.run(coro)
    # restore
    if orig is not None:
        somfy_mod.SomfyPoEMotor = orig
    assert res.get("type") == "create_entry"
    assert res.get("data", {}).get("ip") == "127.0.0.1"
    assert getattr(flow, "_unique_id", None) == "AA:BB:CC:DD"


def test_zeroconf_step_prompts_for_pin_when_ssl_reachable():
    flow = config_flow.SomfyPoEConfigFlow()
    flow.hass = FakeHA()
    _attach_flow_helpers(flow)

    orig_ssl_probe = config_flow._async_has_ssl_server

    async def _probe(_ip, _port=443, _timeout=3.0):
        return True

    config_flow._async_has_ssl_server = _probe
    try:
        discovery = DiscoveryInfo(name="Synergy Service._somfy._udp.local.", ip_address="192.168.1.20")
        res = asyncio.run(flow.async_step_zeroconf(discovery))
    finally:
        config_flow._async_has_ssl_server = orig_ssl_probe

    assert res.get("type") == "form"
    assert res.get("step_id") == "zeroconf_confirm"
    assert res.get("description_placeholders", {}).get("ip") == "192.168.1.20"


def test_zeroconf_step_aborts_when_ssl_not_reachable():
    flow = config_flow.SomfyPoEConfigFlow()
    flow.hass = FakeHA()
    _attach_flow_helpers(flow)

    orig_ssl_probe = config_flow._async_has_ssl_server

    async def _probe(_ip, _port=443, _timeout=3.0):
        return False

    config_flow._async_has_ssl_server = _probe
    try:
        discovery = DiscoveryInfo(name="Synergy Service._somfy._udp.local.", ip_address="192.168.1.20")
        res = asyncio.run(flow.async_step_zeroconf(discovery))
    finally:
        config_flow._async_has_ssl_server = orig_ssl_probe

    assert res.get("type") == "abort"
    assert res.get("reason") == "no_ssl_on_443"


def test_zeroconf_confirm_sets_mac_unique_id_on_create():
    flow = config_flow.SomfyPoEConfigFlow()
    flow.hass = FakeHA()
    _attach_flow_helpers(flow)
    flow._discovered_ip = "192.168.1.20"

    somfy_mod = importlib.import_module("custom_components.somfy_poe.somfy")
    orig = getattr(somfy_mod, "SomfyPoEMotor", None)
    somfy_mod.SomfyPoEMotor = MockMotor
    try:
        res = asyncio.run(flow.async_step_zeroconf_confirm({"pin": "0000"}))
    finally:
        if orig is not None:
            somfy_mod.SomfyPoEMotor = orig

    assert res.get("type") == "create_entry"
    assert res.get("data", {}).get("ip") == "192.168.1.20"
    assert getattr(flow, "_unique_id", None) == "AA:BB:CC:DD"









