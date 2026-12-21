"""Base entities."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import DOMAIN, SIGNAL_HOUSE
from .house import House
from .tracker import VisitTracker


class _Entity(Entity):
    """Entity that writes its state when a signal arrives."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _signal: str

    def __init__(
        self, platform: str, object_id: str, key: str, device: str, device_name: str
    ) -> None:
        self._attr_translation_key = key
        self._attr_unique_id = object_id
        self.entity_id = f"{platform}.{DOMAIN}_{slugify(object_id)}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device)},
            name=device_name,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._signal, self.async_write_ha_state
            )
        )


class CameraEntity(_Entity):
    """Follows one camera."""

    def __init__(self, tracker: VisitTracker, platform: str, key: str) -> None:
        super().__init__(
            platform,
            f"{tracker.camera}_{key}",
            key,
            tracker.camera,
            f"Doorbell Visits {tracker.camera}",
        )
        self.tracker = tracker
        self._signal = tracker.signal


class HouseEntity(_Entity):
    """Follows the household."""

    _signal = SIGNAL_HOUSE

    def __init__(
        self, house: House, platform: str, key: str, object_id: str | None = None
    ) -> None:
        super().__init__(
            platform, object_id or key, key, "house", "Doorbell Visits house"
        )
        self.house = house
