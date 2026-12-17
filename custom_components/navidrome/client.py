"""Build an integration-scoped TLS client, with no global trust changes."""

import ssl
from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import NavidromeAPI
from .const import CA_FILE, CONF_CA_PEM, CONF_PRIVATE_CA


def _load_ca(path: str, pem: str | None) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if pem is not None:
        context.load_verify_locations(cadata=pem)
    else:
        # Keep the v1.0 file-based configuration usable across upgrades.
        context.load_verify_locations(cafile=path)
    return context


async def make_api(hass: HomeAssistant, data: Mapping[str, Any]) -> NavidromeAPI:
    tls = True
    if data.get(CONF_PRIVATE_CA):
        tls = await hass.async_add_executor_job(
            _load_ca, hass.config.path(CA_FILE), data.get(CONF_CA_PEM)
        )
    return NavidromeAPI(
        async_get_clientsession(hass),
        data["url"],
        data["username"],
        data.get("password", ""),
        data.get("api_key", ""),
        tls,
    )
