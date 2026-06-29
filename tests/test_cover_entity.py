import asyncio
import types
import sys

# Provide minimal homeassistant component stubs for importing cover
sys.modules["homeassistant"] = types.ModuleType("homeassistant")
cov_mod = types.ModuleType("homeassistant.components.cover")
setattr(cov_mod, "CoverEntity", object)
setattr(cov_mod, "CoverEntityFeature", types.SimpleNamespace(OPEN=1, CLOSE=2, SET_POSITION=4, STOP=8))
setattr(cov_mod, "CoverDeviceClass", types.SimpleNamespace(SHADE="shade"))
class _Desc:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
setattr(cov_mod, "CoverEntityDescription", _Desc)
sys.modules["homeassistant.components.cover"] = cov_mod

# Provide minimal homeassistant stubs required by package import
core_mod = types.ModuleType("homeassistant.core")
setattr(core_mod, "HomeAssistant", object)
sys.modules["homeassistant.core"] = core_mod
cfg_mod = types.ModuleType("homeassistant.config_entries")
setattr(cfg_mod, "CONN_CLASS_LOCAL_PUSH", "local_push")
setattr(cfg_mod, "ConfigEntry", object)
setattr(cfg_mod, "ConfigFlow", type("ConfigFlow", (), {"__init_subclass__": classmethod(lambda cls, **kwargs: None)}))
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
setattr(updcoord, "DataUpdateCoordinator", type("DUC", (), {}))
setattr(updcoord, "UpdateFailed", Exception)
sys.modules["homeassistant.helpers.update_coordinator"] = updcoord
ent_mod = types.ModuleType("homeassistant.helpers.entity")
setattr(ent_mod, "DeviceInfo", dict)
sys.modules["homeassistant.helpers.entity"] = ent_mod

from custom_components.somfy_poe.cover import SomfyPoECover


class MockClient:
    def __init__(self):
        self._calls = []
    def move_up(self):
        self._calls.append(("move_up",))
    def move_down(self):
        self._calls.append(("move_down",))
    def move_to(self, position):
        self._calls.append(("move_to", position))
    def move_stop(self):
        self._calls.append(("move_stop",))


class MockCoordinator:
    def __init__(self, position):
        self.data = {"info": {"name": "Test", "mac": "AA:BB"}, "position": position}
    async def async_request_refresh(self):
        return True
    async def async_refresh(self):
        return True
    def async_set_updated_data(self, data):
        self.data = data


def test_cover_calls_client_methods():
    client = MockClient()
    coord = MockCoordinator({"value": 58, "status": "stopped", "direction": "down / close"})
    data = {"coordinator": coord, "client": client, "async_update_data": (lambda: True)}
    cover = SomfyPoECover("entry1", "Name", data)
    # Provide a minimal hass with executor helper
    async def _exec(func, *a, **k):
        return func(*a, **k)
    cover.hass = types.SimpleNamespace(async_add_executor_job=_exec)

    asyncio.run(cover.async_open_cover())
    asyncio.run(cover.async_close_cover())
    asyncio.run(cover.async_set_cover_position(position=20))
    asyncio.run(cover.async_stop_cover())

    assert ("move_up",) in client._calls
    assert ("move_down",) in client._calls
    assert ("move_to", 80) in client._calls
    assert ("move_stop",) in client._calls


def test_cover_position_and_motion_state():
    client = MockClient()
    coord = MockCoordinator({"value": 100, "status": "stopped", "direction": "down / close"})
    cover = SomfyPoECover("entry1", "Name", {"coordinator": coord, "client": client})

    assert cover._attr_device_class == "shade"
    assert cover._attr_supported_features == 1 | 2 | 4 | 8
    assert cover.current_cover_position == 0
    assert cover.is_closed is True
    assert cover.is_opening is False
    assert cover.is_closing is False

    coord.data["position"] = {"value": 40, "status": "moving", "direction": "up / open"}
    assert cover.current_cover_position == 60
    assert cover.is_opening is True
    assert cover.is_closing is False

    coord.data["position_response"] = {"position": {"value": 40, "status": "moving", "direction": "up / open"}}
    assert cover.is_opening is True
    assert cover.is_closing is False

    coord.data["position"] = {"value": 70, "status": "moving", "direction": "down / close"}
    coord.data["position_response"] = {"position": {"value": 70, "status": "moving", "direction": "down / close"}}
    assert cover.current_cover_position == 30
    assert cover.is_opening is False
    assert cover.is_closing is True








