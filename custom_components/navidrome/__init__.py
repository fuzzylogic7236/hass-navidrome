"""Navidrome library integration for Home Assistant."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv

from .client import make_api
from .const import DOMAIN
from .coordinator import NavidromeCoordinator, NavidromeEntry
from .proxy import NavidromeView
from .services import register_services

PLATFORMS = (Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config) -> bool:
    hass.http.register_view(NavidromeView(hass))
    register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NavidromeEntry) -> None:
    try:
        api = await make_api(hass, entry.data)
    except (OSError, ValueError) as exc:
        raise ConfigEntryError(
            "Check the Navidrome connection and private CA file"
        ) from exc
    coord = NavidromeCoordinator(hass, entry, api)
    await coord.async_config_entry_first_refresh()
    entry.runtime_data = coord
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: NavidromeEntry) -> None:
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
