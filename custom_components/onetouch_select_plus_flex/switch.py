"""Persist the user's choice to automatically correct the meter clock."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_SYNC_CLOCK
from .runtime import OneTouchConfigEntry, OneTouchRuntime


async def async_setup_entry(
    hass: HomeAssistant, entry: OneTouchConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([OneTouchClockSwitch(entry.runtime_data)])


class OneTouchClockSwitch(SwitchEntity):
    """Correct clock drift at a later Bluetooth connection when enabled."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "sync_clock"

    def __init__(self, runtime: OneTouchRuntime) -> None:
        self._runtime = runtime
        self._attr_unique_id = f"{runtime.address}_sync_clock"
        self._attr_device_info = runtime.device_info

    @property
    def is_on(self) -> bool:
        return self._runtime.entry.options.get(CONF_SYNC_CLOCK, False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set_enabled(False)

    @callback
    def _set_enabled(self, enabled: bool) -> None:
        entry = self._runtime.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_SYNC_CLOCK: enabled}
        )
        self.async_write_ha_state()
