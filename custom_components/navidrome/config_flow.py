"""One shared Navidrome library with optional, explicit listener details."""

from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback

from .api import ApiError, InvalidAuth, TLSFailure, normalize_url
from .client import make_api
from .const import CONF_LISTENERS, CONF_PRIVATE_CA, DOMAIN, NAME


class NavidromeFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self._form("user", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> ConfigFlowResult:
        return await self._form("reauth_confirm", user_input, self._get_reauth_entry())

    async def async_step_reconfigure(self, user_input=None) -> ConfigFlowResult:
        return await self._form(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def _form(self, step, data, entry=None):
        errors = {}
        previous = entry.data if entry else {}
        values = data or previous
        if data is not None:
            try:
                url = normalize_url(data["url"])
                if step == "reauth_confirm" and url != previous["url"]:
                    raise ValueError
            except ValueError:
                errors["url"] = "invalid_url"
            else:
                new = {
                    **data,
                    "url": url,
                    "username": data["username"].strip(),
                    "password": data.get("password", ""),
                    "api_key": data.get("api_key", "").strip(),
                }
                try:
                    client = await make_api(self.hass, new)
                    await client.identify()
                except InvalidAuth:
                    errors["base"] = "invalid_auth"
                except TLSFailure:
                    errors["base"] = "tls"
                except ApiError:
                    errors["base"] = "cannot_connect"
                except OSError:
                    errors["base"] = "ca"
                except ValueError:
                    errors["base"] = "credentials"
                else:
                    if entry:
                        return self.async_update_reload_and_abort(entry, data=new)
                    return self.async_create_entry(title=NAME, data=new)
        schema = vol.Schema(
            {
                vol.Required("url", default=values.get("url", "https://")): str,
                vol.Required("username", default=values.get("username", "")): str,
                vol.Optional(vol.Secret("password"), default=""): str,
                vol.Optional(vol.Secret("api_key"), default=""): str,
                vol.Required(
                    CONF_PRIVATE_CA, default=values.get(CONF_PRIVATE_CA, False)
                ): bool,
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return NavidromeOptions()


class NavidromeOptions(OptionsFlowWithReload):
    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_LISTENERS,
                        default=self.config_entry.options.get(CONF_LISTENERS, ""),
                    ): str,
                }
            ),
        )
