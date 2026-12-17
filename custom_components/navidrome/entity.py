"""One service device for the library. No media player platform."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import NavidromeCoordinator


class NavidromeEntity(CoordinatorEntity[NavidromeCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: NavidromeCoordinator, key: str):
        super().__init__(coordinator)
        self.key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.entry_id)},
            name=NAME,
            entry_type=DeviceEntryType.SERVICE,
            manufacturer=NAME,
            configuration_url=coordinator.api.url,
            sw_version=coordinator.version,
        )
