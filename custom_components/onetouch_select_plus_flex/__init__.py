"""Home Assistant integration for the OneTouch Select Plus Flex."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .runtime import OneTouchConfigEntry, OneTouchRuntime, journal_store

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: OneTouchConfigEntry) -> bool:
    """Load the archive before registering its consumers."""
    runtime = OneTouchRuntime(hass, entry)
    await runtime.journal.async_load()
    entry.runtime_data = runtime
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Versions 0.5 and 0.6 exposed the raw voltage field as a separate entity.
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id == f"{runtime.address}_battery_raw":
            registry.async_remove(entity.entity_id)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OneTouchConfigEntry) -> bool:
    """Unload the meter and its entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: OneTouchConfigEntry) -> None:
    """Remove local measurement history when the user removes the integration."""
    await journal_store(hass, entry.entry_id).async_remove()
