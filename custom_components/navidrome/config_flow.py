"""One shared Navidrome library with optional, explicit listener details."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import FileSelector, FileSelectorConfig

from .api import ApiError, InvalidAuth, TLSFailure, normalize_url
from .certificate import CertificateError, read_uploaded_ca
from .client import make_api
from .const import (
    CA_FILE,
    CONF_CA_PEM,
    CONF_CA_UPLOAD,
    CONF_LISTENERS,
    CONF_PRIVATE_CA,
    DOMAIN,
    NAME,
)


class NavidromeFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _upload_id: str | None = None
    _pending_pem: str | None = None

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

    async def _read_upload(self, upload_id: str) -> None:
        # HA removes the temporary file after reading it. A login retry may
        # resubmit the same ID or omit the file field altogether.
        if self._upload_id == upload_id and self._pending_pem is not None:
            return
        self._pending_pem = None
        self._pending_pem = await self.hass.async_add_executor_job(
            read_uploaded_ca, self.hass, upload_id
        )
        self._upload_id = upload_id

    async def _form(self, step, data, entry=None):
        errors = {}
        previous = entry.data if entry else {}
        values = data or previous
        if data is not None:
            upload_id = data.get(CONF_CA_UPLOAD)
            try:
                if upload_id:
                    await self._read_upload(upload_id)
                url = normalize_url(data["url"])
                if step == "reauth_confirm" and url != previous["url"]:
                    raise ValueError
            except CertificateError as exc:
                errors[CONF_CA_UPLOAD] = str(exc)
            except ValueError:
                errors["url"] = "invalid_url"
            else:
                use_ca = bool(upload_id) or data.get(
                    CONF_PRIVATE_CA,
                    bool(self._pending_pem or previous.get(CONF_PRIVATE_CA)),
                )
                new = {
                    "url": url,
                    "username": data["username"].strip(),
                    "password": data.get("password", ""),
                    "api_key": data.get("api_key", "").strip(),
                    CONF_PRIVATE_CA: use_ca,
                }
                if use_ca and (pem := self._pending_pem or previous.get(CONF_CA_PEM)):
                    new[CONF_CA_PEM] = pem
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
        fields = {
            vol.Required("url", default=values.get("url", "https://")): str,
            vol.Required("username", default=values.get("username", "")): str,
            vol.Optional(vol.Secret("password"), default=""): str,
            vol.Optional(vol.Secret("api_key"), default=""): str,
            vol.Optional(CONF_CA_UPLOAD): FileSelector(
                FileSelectorConfig(accept=".pem,.crt,.cer,.der")
            ),
        }
        # New installations need only the picker. Offer reuse for a saved
        # upload, a login retry, or a manually installed v1.0 certificate.
        if (
            self._pending_pem
            or previous.get(CONF_PRIVATE_CA)
            or await self.hass.async_add_executor_job(
                Path(self.hass.config.path(CA_FILE)).is_file
            )
        ):
            reuse = bool(self._pending_pem or values.get(CONF_PRIVATE_CA))
            fields[vol.Required(CONF_PRIVATE_CA, default=reuse)] = bool
        return self.async_show_form(
            step_id=step, data_schema=vol.Schema(fields), errors=errors
        )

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
