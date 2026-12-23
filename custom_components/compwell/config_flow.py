"""Collect the two login steps without a redundant validation login."""

from hashlib import sha256

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from . import DEFAULT_REFRESH, DOMAIN

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class CompWellConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return CompWellOptionsFlow()

    async def async_step_user(self, user_input=None):
        if user_input is not None and user_input["property"].strip():
            self.property_name = user_input["property"].strip()
            return await self.async_step_credentials()
        return self.async_show_form(
            step_id="user",
            errors={"base": "invalid_input"} if user_input is not None else {},
            data_schema=vol.Schema({vol.Required("property"): str}),
        )

    async def async_step_credentials(self, user_input=None):
        if (
            user_input is not None
            and user_input["username"].strip()
            and user_input["password"]
        ):
            data = {
                "property": self.property_name,
                "username": user_input["username"].strip(),
                "password": user_input["password"],
            }
            identity = (
                self.property_name.casefold() + "\n" + data["username"].casefold()
            )
            await self.async_set_unique_id(sha256(identity.encode()).hexdigest())
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title="CompWell.se Water & Temperature", data=data
            )
        return self.async_show_form(
            step_id="credentials",
            errors={"base": "invalid_input"} if user_input is not None else {},
            data_schema=vol.Schema(
                {
                    vol.Required("username"): str,
                    vol.Required("password"): PASSWORD,
                }
            ),
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        entry = self._get_reauth_entry()
        if user_input is not None and user_input["password"]:
            return self.async_update_reload_and_abort(
                entry,
                data_updates={
                    **user_input,
                    "revision": entry.data.get("revision", 0) + 1,
                },
            )
        return self.async_show_form(
            step_id="reauth_confirm",
            errors={"base": "invalid_input"} if user_input is not None else {},
            data_schema=vol.Schema(
                {
                    vol.Required("password"): PASSWORD,
                }
            ),
        )


class CompWellOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get("refresh_time", DEFAULT_REFRESH)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required("refresh_time", default=current): TimeSelector()}
            ),
        )
