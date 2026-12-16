"""Estimated low battery at the time of the newest stored measurement."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .protocol import LOW_BATTERY_PERCENT
from .runtime import OneTouchConfigEntry, OneTouchRuntime


async def async_setup_entry(
    hass: HomeAssistant, entry: OneTouchConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([OneTouchLowBattery(entry.runtime_data)])


class OneTouchLowBattery(BinarySensorEntity):
    """Report low estimated charge without treating missing data as normal."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "battery_low"

    def __init__(self, runtime: OneTouchRuntime) -> None:
        self._runtime = runtime
        self._attr_unique_id = f"{runtime.address}_battery_low"
        self._attr_device_info = runtime.device_info

    @property
    def is_on(self) -> bool | None:
        item = self._runtime.journal.head
        percent = item.record.reading.battery_percent if item else None
        return percent <= LOW_BATTERY_PERCENT if percent is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, int | str | None]:
        item = self._runtime.journal.head
        return {
            "threshold_percent": LOW_BATTERY_PERCENT,
            "measured_at": item.measured_at.isoformat()
            if item and item.record.reading.meter_seconds else None,
            "source": "estimated_cr2032",
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._runtime.signal, self.async_write_ha_state)
        )
