"""Offer a scan only for a Navidrome administrator."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .api import ApiError
from .entity import NavidromeEntity


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.runtime_data.admin:
        async_add_entities([Scan(entry.runtime_data, "scan_library")])


class Scan(NavidromeEntity, ButtonEntity):
    async def async_press(self):
        if self.coordinator.data["scanning"]:
            raise HomeAssistantError("Navidrome is already scanning")
        try:
            await self.coordinator.api.call("startScan")
        except ApiError as exc:
            raise HomeAssistantError(str(exc)) from exc
        await self.coordinator.async_request_refresh()
