"""Service connectivity and scanner state."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .entity import NavidromeEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        [Online(entry.runtime_data, "online"), Scanning(entry.runtime_data, "scanning")]
    )


class Online(NavidromeEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.last_update_success


class Scanning(NavidromeEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self):
        return self.coordinator.data["scanning"]
