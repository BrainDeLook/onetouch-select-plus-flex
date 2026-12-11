"""Publish the last glucose result received from the meter."""

import asyncio
import logging
from time import monotonic
from zoneinfo import ZoneInfo

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, UnitOfBloodGlucoseConcentration
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_ADAPTER, DOMAIN
from .protocol import NOTIFY_UUID, WRITE_UUID, OneTouchProtocol, ProtocolError

_LOGGER = logging.getLogger(__name__)
_SYNC_INTERVAL = 30
_WAKE_GAP = 5
_RETRY_INTERVAL = 5


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a sensor for the configured meter."""
    async_add_entities([OneTouchGlucoseSensor(entry)])


class OneTouchGlucoseSensor(RestoreSensor):
    """Keep the last result visible when the meter is sleeping."""

    _attr_device_class = SensorDeviceClass.BLOOD_GLUCOSE_CONCENTRATION
    _attr_native_unit_of_measurement = UnitOfBloodGlucoseConcentration.MILLIMOLE_PER_LITER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "glucose"

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._address: str = entry.data[CONF_ADDRESS]
        self._adapter: str | None = entry.data.get(CONF_ADAPTER)
        self._attr_unique_id = f"{self._address}_glucose"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._address)},
            connections={(CONNECTION_BLUETOOTH, self._address)},
            manufacturer="LifeScan",
            model="OneTouch Select Plus Flex",
            name="OneTouch Select Plus Flex",
        )
        self._last_seen: float | None = None
        self._next_sync = 0.0
        self._task: asyncio.Task[None] | None = None
        self._last_error: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the result and listen for the meter to wake up."""
        await super().async_added_to_hass()
        if (previous := await self.async_get_last_sensor_data()) is not None:
            self._attr_native_value = previous.native_value
        if (state := await self.async_get_last_state()) is not None:
            self._attr_extra_state_attributes = {
                key: state.attributes[key]
                for key in ("measured_at", "record_id")
                if key in state.attributes
            }

        self.async_on_remove(
            bluetooth.async_register_advertisement_callback(
                self.hass, self._async_seen, self._address
            )
        )
        if info := bluetooth.async_last_service_info(self.hass, self._address, True):
            self._async_seen(info)

    @callback
    def _async_seen(self, info: bluetooth.BluetoothServiceInfoBleak) -> None:
        """Sync immediately after radio silence, or at the normal cadence."""
        if (
            not info.connectable
            or (self._adapter is not None and info.source != self._adapter)
        ):
            return
        now = monotonic()
        waking = self._last_seen is None or now - self._last_seen >= _WAKE_GAP
        self._last_seen = now
        if self._task is not None or (not waking and now < self._next_sync):
            return
        self._next_sync = now + _SYNC_INTERVAL
        self._task = self._entry.async_create_background_task(
            self.hass, self._async_sync(), "read OneTouch glucose", eager_start=False
        )

    async def _async_sync(self) -> None:
        """Read a result over GATT and publish a state change when it differs."""
        try:
            if self._adapter is None:
                device = bluetooth.async_ble_device_from_address(self.hass, self._address)
            else:
                device = next(
                    (
                        item.ble_device
                        for item in bluetooth.async_scanner_devices_by_address(
                            self.hass, self._address
                        )
                        if item.scanner.source == self._adapter
                    ),
                    None,
                )
            if device is None:
                return

            async with asyncio.timeout(45):
                client = await establish_connection(
                    BleakClientWithServiceCache, device, device.name or "OneTouch",
                    max_attempts=1,
                )
                try:
                    write_characteristic = client.services.get_characteristic(WRITE_UUID)
                    if write_characteristic is None:
                        raise ProtocolError("OneTouch write characteristic is missing")

                    async def write(data: bytes) -> None:
                        await client.write_gatt_char(
                            write_characteristic,
                            data,
                            response="write-without-response"
                            not in write_characteristic.properties,
                        )

                    protocol = OneTouchProtocol(write)
                    await client.start_notify(NOTIFY_UUID, protocol.notification)
                    reading = await protocol.latest_reading()
                finally:
                    await client.disconnect()
        except (BleakError, ProtocolError, TimeoutError, OSError) as exc:
            self._next_sync = monotonic() + _RETRY_INTERVAL
            message = str(exc) or type(exc).__name__
            if message != self._last_error:
                _LOGGER.warning("OneTouch Bluetooth sync failed: %s", message)
                self._last_error = message
            return
        finally:
            self._last_seen = monotonic()
            self._task = None

        self._last_error = None
        if reading is None:
            return
        measured_at = reading.local_time.replace(
            tzinfo=ZoneInfo(self.hass.config.time_zone)
        )
        value = round(reading.mg_dl / 18.0182, 1)
        attributes = {
            "measured_at": measured_at.isoformat(),
            "record_id": reading.record_id,
        }
        if self.native_value == value and self.extra_state_attributes == attributes:
            return
        self._attr_native_value = value
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()
