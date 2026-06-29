from __future__ import annotations

"""Options flow for Somfy PoE integration.

This module exposes scan interval configuration after the integration is set up.
"""

import voluptuous as vol

from homeassistant import config_entries

from .const import (
    CONF_LED_STATE,
    CONF_RAMP_SOFTSTARTDOWN,
    CONF_RAMP_SOFTSTARTUP,
    CONF_RAMP_SOFTSTOPDOWN,
    CONF_RAMP_SOFTSTOPUP,
    CONF_SCAN_INTERVAL,
    CONF_SPEED_DOWN,
    CONF_SPEED_SLOW,
    CONF_SPEED_UP,
    DEFAULT_SCAN_INTERVAL,
)


class OptionsFlowHandler(config_entries.OptionsFlow):
    def __init__(self, config_entry):
        # Avoid assigning to the read-only `config_entry` property
        # provided by the base class. Store the entry privately instead.
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        errors = {}

        if user_input is not None:
            # Only scan interval is accepted in options
            return self.async_create_entry(title="", data=user_input)

        options = self._config_entry.options
        schema_dict = {
            vol.Required(CONF_SCAN_INTERVAL, default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)): int,
        }

        data_schema = vol.Schema(schema_dict, extra=vol.PREVENT_EXTRA)
        return self.async_show_form(step_id="init", data_schema=data_schema, errors=errors)

