"""Library metrics and opt-in per-user activity."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory

from .entity import NavidromeEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(
                Metric(coordinator, key)
                for key in (
                    "version",
                    "tracks",
                    "artists",
                    "albums",
                    "last_scan",
                    "scan_error",
                    "active_listeners",
                    "sessions",
                )
            ),
            *(Listener(coordinator, name) for name in sorted(coordinator.watched)),
        ]
    )


class Metric(NavidromeEntity, SensorEntity):
    def __init__(self, coord, key):
        super().__init__(coord, key)
        if key == "last_scan":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if key in ("version", "scan_error"):
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self):
        return self.coordinator.data.get(self.key)


class Listener(NavidromeEntity, SensorEntity):
    def __init__(self, coord, name):
        super().__init__(coord, "listener_" + name)
        self._attr_translation_key = "listener"
        self._attr_translation_placeholders = {"username": name}
        self.user = name

    @property
    def sessions(self):
        return self.coordinator.data["listeners"].get(self.user, [])

    @property
    def native_value(self):
        if not self.sessions:
            return "idle"
        return (self.sessions[0].get("title") or "playing")[:250]

    @property
    def extra_state_attributes(self):
        return {"sessions": self.sessions}
