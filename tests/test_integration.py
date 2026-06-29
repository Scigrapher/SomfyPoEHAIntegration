import asyncio
import sys
import types

# Build a minimal fake homeassistant package to allow importing our integration
fake_ha = types.ModuleType("homeassistant")
fake_ha.config_entries = types.SimpleNamespace(CONN_CLASS_LOCAL_PUSH="local_push")

# Core HomeAssistant stub
class FakeHomeAssistant:
    def __init__(self):
        self.data = {}
        self._tasks = []
        self.services = ServicesRegistry(self)
        self.config_entries = ConfigEntries(self)
    def async_create_task(self, coro):
        # schedule and store task
        task = asyncio.get_event_loop().create_task(coro)
        self._tasks.append(task)
        return task
    async def async_add_executor_job(self, func, *args, **kwargs):
        # run sync function in test
        return func(*args, **kwargs)

fake_ha.core = types.SimpleNamespace(HomeAssistant=FakeHomeAssistant)

# Helpers: device_registry and entity_registry stubs
class DummyDeviceRegistry:
    def async_get_or_create(self, **kwargs):
        return None
    def async_get(self, device_id):
        return None

def async_get_device_registry(hass):
    return DummyDeviceRegistry()

class DummyEntityRegistry:
    def async_get(self, entity_id):
        return None

def async_get_entity_registry(hass):
    return DummyEntityRegistry()

# Update coordinator stub
class DataUpdateCoordinator:
    def __init__(self, hass, logger, name, update_method, update_interval=None):
        self.hass = hass
        self.update_method = update_method
        self.data = {}
        self.update_interval = update_interval
    async def async_refresh(self):
        self.data = await self.update_method()
    async def async_request_refresh(self):
        self.data = await self.update_method()

class UpdateFailed(Exception):
    pass

# Services registry stub
class ServicesRegistry:
    def __init__(self, hass):
        self._hass = hass
        self._registry = {}
    def async_register(self, domain, service, handler, schema=None):
        self._registry[(domain, service)] = (handler, schema)
    def async_remove(self, domain, service):
        self._registry.pop((domain, service), None)
    async def async_call(self, domain, service, data):
        handler, schema = self._registry.get((domain, service), (None, None))
        if handler is None:
            raise RuntimeError("service not found")
        call = types.SimpleNamespace(service=service, data=data)
        # handler is async function
        return await handler(call)

# Config entries stub which will forward to platform setup functions
class ConfigEntries:
    def __init__(self, hass):
        self._hass = hass
    async def async_forward_entry_setup(self, entry, platform):
        # import platform module
        mod = importlib.import_module(f"custom_components.somfy_poe.{platform}")
        # platform.async_setup_entry(hass, entry, async_add_entities)
        created = []
        def async_add_entities(entities, update_before_add=False):
            created.extend(entities)
        await mod.async_setup_entry(self._hass, entry, async_add_entities)
        return created

    async def async_forward_entry_setups(self, entry, platforms):
        for platform in platforms:
            await self.async_forward_entry_setup(entry, platform)

# Populate fake_homeassistant modules
fake_ha.config_entries = types.SimpleNamespace(CONN_CLASS_LOCAL_PUSH="local_push")
fake_ha.core = types.SimpleNamespace(HomeAssistant=FakeHomeAssistant)
fake_ha.helpers = types.SimpleNamespace()

# Attach submodules
sys.modules["homeassistant"] = fake_ha
sys.modules["homeassistant.core"] = types.ModuleType("homeassistant.core")
setattr(sys.modules["homeassistant.core"], "HomeAssistant", FakeHomeAssistant)
cfg_mod = types.ModuleType("homeassistant.config_entries")
setattr(cfg_mod, "CONN_CLASS_LOCAL_PUSH", "local_push")
setattr(cfg_mod, "ConfigEntry", object)
sys.modules["homeassistant.config_entries"] = cfg_mod
sys.modules["homeassistant.helpers"] = types.ModuleType("homeassistant.helpers")
# helpers.update_coordinator
updcoord_mod = types.ModuleType("homeassistant.helpers.update_coordinator")
setattr(updcoord_mod, "DataUpdateCoordinator", DataUpdateCoordinator)
setattr(updcoord_mod, "UpdateFailed", UpdateFailed)
sys.modules["homeassistant.helpers.update_coordinator"] = updcoord_mod
# helpers.device_registry and entity_registry
devreg_mod = types.ModuleType("homeassistant.helpers.device_registry")
setattr(devreg_mod, "async_get", async_get_device_registry)
sys.modules["homeassistant.helpers.device_registry"] = devreg_mod
entreg_mod = types.ModuleType("homeassistant.helpers.entity_registry")
setattr(entreg_mod, "async_get", async_get_entity_registry)
sys.modules["homeassistant.helpers.entity_registry"] = entreg_mod
# components stubs for cover and sensor
class _Desc:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)

cover_mod = types.ModuleType("homeassistant.components.cover")
setattr(cover_mod, "CoverEntity", object)
setattr(cover_mod, "CoverEntityFeature", types.SimpleNamespace(OPEN=1, CLOSE=2, SET_POSITION=4, STOP=8))
setattr(cover_mod, "CoverEntityDescription", _Desc)
sys.modules["homeassistant.components.cover"] = cover_mod
sensor_mod = types.ModuleType("homeassistant.components.sensor")
setattr(sensor_mod, "SensorEntity", object)
setattr(sensor_mod, "SensorEntityDescription", _Desc)
sys.modules["homeassistant.components.sensor"] = sensor_mod
number_mod = types.ModuleType("homeassistant.components.number")
setattr(number_mod, "NumberEntity", object)
setattr(number_mod, "NumberEntityDescription", _Desc)
setattr(number_mod, "NumberMode", types.SimpleNamespace(SLIDER="slider"))
sys.modules["homeassistant.components.number"] = number_mod
select_mod = types.ModuleType("homeassistant.components.select")
setattr(select_mod, "SelectEntity", object)
setattr(select_mod, "SelectEntityDescription", _Desc)
sys.modules["homeassistant.components.select"] = select_mod
switch_mod = types.ModuleType("homeassistant.components.switch")
setattr(switch_mod, "SwitchEntity", object)
setattr(switch_mod, "SwitchEntityDescription", _Desc)
sys.modules["homeassistant.components.switch"] = switch_mod
entity_mod = types.ModuleType("homeassistant.helpers.entity")
setattr(entity_mod, "DeviceInfo", dict)
setattr(entity_mod, "EntityCategory", types.SimpleNamespace(CONFIG="config"))
sys.modules["homeassistant.helpers.entity"] = entity_mod

# voluptuous is optional in the test environment; integration code falls back if missing

# Now import the integration modules
import importlib
integration = importlib.import_module("custom_components.somfy_poe.__init__")
# Point to our vendored somfy module and replace SomfyPoEMotor with a mock
somfy_mod = importlib.import_module("custom_components.somfy_poe.somfy")

class MockMotor:
    position_sequence = None

    def __init__(self, ip_address, pin_code, timeout=5.0):
        self.base_url = f"https://{ip_address}/"
        self._calls = []
        self._position_sequence = list(type(self).position_sequence) if type(self).position_sequence is not None else None
    def status_info(self):
        self._calls.append(("status_info",))
        return {"name": "TestMotor", "mac": "AA:BB:CC:DD", "model": "X", "firmware": "1.2.3"}
    def status_position(self):
        self._calls.append(("status_position",))
        if self._position_sequence:
            if len(self._position_sequence) > 1:
                return self._position_sequence.pop(0)
            return self._position_sequence[0]
        return {"position": {"status": "stopped", "position": 42}}
    def status_speeds_range(self):
        self._calls.append(("status_speeds_range",))
        return {"speeds_range": {"min": 10.0, "max": 28.0, "default": 25.0, "default_slow": 15.0}}
    def status_ramps_range(self):
        self._calls.append(("status_ramps_range",))
        return {"ramps_range": {"min": 500.0, "max": 2500.0, "default": 1500.0}}
    def settings_endlimit(self, endlimit, mode, wink=False):
        self._calls.append(("settings_endlimit", endlimit, mode, wink))
    def settings_speeds(self, up, down, slow):
        self._calls.append(("settings_speeds", up, down, slow))
    def settings_ramps(self, softstartup, softstartdown, softstopup, softstopdown):
        self._calls.append(("settings_ramps", softstartup, softstartdown, softstopup, softstopdown))
    def settings_name(self, name):
        self._calls.append(("settings_name", name))
    def settings_led(self, state):
        self._calls.append(("settings_led", state))
    def settings_backtofactory(self, value, wink=False):
        self._calls.append(("settings_backtofactory", value, wink))
    def move_up(self):
        self._calls.append(("move_up",))
    def move_down(self):
        self._calls.append(("move_down",))
    def move_to(self, position):
        self._calls.append(("move_to", position))
    def move_stop(self):
        self._calls.append(("move_stop",))

# Replace SomfyPoEMotor with MockMotor
somfy_mod.SomfyPoEMotor = MockMotor

def test_services_and_sensors_integration():
    async def _run():
        hass = FakeHomeAssistant()
        # create a fake ConfigEntry-like object
        entry = types.SimpleNamespace(data={"ip": "127.0.0.1:1234", "pin": "0000"}, unique_id="AA:BB:CC:DD", entry_id="entry1", title="TestMotor")
        entry.options = {}

        # call async_setup_entry
        setup_result = await integration.async_setup_entry(hass, entry)
        assert setup_result is True

        # ensure services registered
        services = hass.services
        # Call set_name service
        await services.async_call(integration.DOMAIN, integration.SERVICE_SET_NAME, {"name": "NewName"})
        # Call set_led service
        await services.async_call(integration.DOMAIN, integration.SERVICE_SET_LED, {"state": True})
        # Call factory reset
        await services.async_call(integration.DOMAIN, integration.SERVICE_FACTORY_RESET, {"value": "all"})
        # Call endlimit reset
        await services.async_call(integration.DOMAIN, integration.SERVICE_ENDLIMIT_RESET, {"endlimit": "up"})
        # Call set_endlimits
        await services.async_call(integration.DOMAIN, integration.SERVICE_SET_ENDLIMITS, {"endlimit": "down", "mode": "atcurrentposition"})
        # Call set_speeds
        await services.async_call(integration.DOMAIN, integration.SERVICE_SET_SPEEDS, {"up": 10, "down": 10, "slow": 5})
        # Call set_ramps
        await services.async_call(integration.DOMAIN, integration.SERVICE_SET_RAMPS, {"softstartup": 1, "softstartdown": 2, "softstopup": 3, "softstopdown": 4})
        # Start move up
        await services.async_call(integration.DOMAIN, integration.SERVICE_START_MOVE, {"direction": "up"})
        # Start move down
        await services.async_call(integration.DOMAIN, integration.SERVICE_START_MOVE, {"direction": "down"})
        # Stop movement
        await services.async_call(integration.DOMAIN, integration.SERVICE_STOP_MOVE, {})

        # Inspect stored client calls
        client = hass.data[integration.DOMAIN][entry.entry_id]["client"]
        assert ("settings_name", "NewName") in client._calls
        assert ("settings_led", True) in client._calls
        assert ("settings_backtofactory", "all", False) in client._calls
        assert any(c[0] == "settings_endlimit" for c in client._calls)
        assert any(c[0] == "settings_speeds" for c in client._calls)
        assert any(c[0] == "settings_ramps" for c in client._calls)
        assert client._calls.count(("status_speeds_range",)) == 1
        assert client._calls.count(("status_ramps_range",)) == 1
        assert ("move_up",) in client._calls
        assert ("move_down",) in client._calls
        assert ("move_stop",) in client._calls

    asyncio.run(_run())


def test_motion_triggers_fast_polling_then_restores_normal_interval():
    async def _run():
        hass = FakeHomeAssistant()
        entry = types.SimpleNamespace(data={"ip": "127.0.0.1:1234", "pin": "0000"}, unique_id="AA:BB:CC:DD", entry_id="entry1", title="TestMotor")
        entry.options = {}

        setup_result = await integration.async_setup_entry(hass, entry)
        assert setup_result is True

        client = hass.data[integration.DOMAIN][entry.entry_id]["client"]
        coordinator = hass.data[integration.DOMAIN][entry.entry_id]["coordinator"]

        # The initial refresh should use the normal polling interval.
        assert int(coordinator.update_interval.total_seconds()) == 30

        # Simulate the device reporting movement, then stopped on the next refresh.
        client._position_sequence = [
            {"position": {"status": "moving", "position": 90, "direction": "up / open"}},
            {"position": {"status": "stopped", "position": 100, "direction": "up / open"}},
        ]

        services = hass.services
        await services.async_call(integration.DOMAIN, integration.SERVICE_START_MOVE, {"direction": "up", "entry_id": entry.entry_id})

        # Motion should switch polling to the fast cadence and avoid polling info while moving.
        assert int(coordinator.update_interval.total_seconds()) == 1
        assert client._calls.count(("status_info",)) == 1
        assert client._calls.count(("status_position",)) >= 2
        assert client._calls.count(("status_speeds_range",)) == 1
        assert client._calls.count(("status_ramps_range",)) == 1

        await coordinator.async_request_refresh()

        # Once stopped, the coordinator should refresh info and return to the normal interval.
        assert int(coordinator.update_interval.total_seconds()) == 30
        assert client._calls.count(("status_info",)) >= 2
        assert coordinator.data["position_response"]["position"]["status"] == "stopped"

    asyncio.run(_run())


def test_setup_applies_device_configuration_options():
    async def _run():
        hass = FakeHomeAssistant()
        entry = types.SimpleNamespace(data={"ip": "127.0.0.1:1234", "pin": "0000"}, unique_id="AA:BB:CC:DD", entry_id="entry1", title="TestMotor")
        entry.options = {
            "scan_interval": 30,
            "speed_up": 10,
            "speed_down": 11,
            "speed_slow": 6,
            "ramp_softstartup": 1,
            "ramp_softstartdown": 2,
            "ramp_softstopup": 3,
            "ramp_softstopdown": 4,
            "led_state": False,
        }

        setup_result = await integration.async_setup_entry(hass, entry)
        assert setup_result is True

        client = hass.data[integration.DOMAIN][entry.entry_id]["client"]
        assert ("settings_speeds", 10, 11, 6) in client._calls
        assert ("settings_ramps", 1, 2, 3, 4) in client._calls
        assert ("settings_led", False) in client._calls

    asyncio.run(_run())


def test_configuration_entities_have_expected_categories():
    async def _run():
        hass = FakeHomeAssistant()
        entry = types.SimpleNamespace(data={"ip": "127.0.0.1:1234", "pin": "0000"}, unique_id="AA:BB:CC:DD", entry_id="entry1", title="TestMotor")
        entry.options = {
            "scan_interval": 30,
            "speed_up": 10,
            "speed_down": 11,
            "speed_slow": 6,
            "ramp_softstartup": 1,
            "ramp_softstartdown": 2,
            "ramp_softstopup": 3,
            "ramp_softstopdown": 4,
            "led_state": True,
        }

        setup_result = await integration.async_setup_entry(hass, entry)
        assert setup_result is True

        sensor_platform = importlib.import_module("custom_components.somfy_poe.sensor")
        number_platform = importlib.import_module("custom_components.somfy_poe.number")
        select_platform = importlib.import_module("custom_components.somfy_poe.select")
        switch_platform = importlib.import_module("custom_components.somfy_poe.switch")
        sensor_entities = []
        number_entities = []
        select_entities = []
        switch_entities = []

        def async_add_entities(new_entities, update_before_add=False):
            sensor_entities.extend(new_entities)

        def async_add_number_entities(new_entities, update_before_add=False):
            number_entities.extend(new_entities)

        def async_add_select_entities(new_entities, update_before_add=False):
            select_entities.extend(new_entities)

        def async_add_switch_entities(new_entities, update_before_add=False):
            switch_entities.extend(new_entities)

        await sensor_platform.async_setup_entry(hass, entry, async_add_entities)
        await number_platform.async_setup_entry(hass, entry, async_add_number_entities)
        await select_platform.async_setup_entry(hass, entry, async_add_select_entities)
        await switch_platform.async_setup_entry(hass, entry, async_add_switch_entities)

        sensor_by_key = {ent.entity_description.key: ent for ent in sensor_entities}
        number_by_key = {ent.entity_description.key: ent for ent in number_entities}
        select_by_key = {ent.entity_description.key: ent for ent in select_entities}
        switch_by_key = {ent.entity_description.key: ent for ent in switch_entities}

        assert "led_state" not in sensor_by_key
        assert switch_by_key["led_state"].entity_description.entity_category == "config"
        assert number_by_key["speed_up"].entity_description.entity_category == "config"
        assert number_by_key["speed_down"].entity_description.entity_category == "config"
        assert number_by_key["speed_slow"].entity_description.entity_category == "config"
        assert select_by_key["ramp_softstartup"].entity_description.entity_category == "config"
        assert select_by_key["ramp_softstartdown"].entity_description.entity_category == "config"
        assert select_by_key["ramp_softstopup"].entity_description.entity_category == "config"
        assert select_by_key["ramp_softstopdown"].entity_description.entity_category == "config"

        assert number_by_key["speed_up"]._attr_native_min_value == 10.0
        assert number_by_key["speed_up"]._attr_native_max_value == 28.0
        assert select_by_key["ramp_softstartup"]._attr_options[0] == "500"
        assert select_by_key["ramp_softstartup"]._attr_options[-1] == "2500"

    asyncio.run(_run())








