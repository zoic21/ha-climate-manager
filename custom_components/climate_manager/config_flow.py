"""The sidebar panel handles all room configuration."""

import voluptuous as vol
from homeassistant import config_entries

from .const import DOMAIN


class ClimateManagerFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create one local manager per installation."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=vol.Schema({}))
        return self.async_create_entry(title="Climate Manager", data={})
