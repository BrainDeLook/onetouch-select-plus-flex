"""Publish the last glucose result received from the meter."""

import asyncio
from datetime import UTC, datetime
import logging
from time import monotonic
from zoneinfo import ZoneInfo

from bleak.exc import BleakError

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfBloodGlucoseConcentration,
    UnitOfElectricPotential,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.dt import parse_datetime

from .client import async_meter, async_read_identification
from .protocol import ProtocolError
from .runtime import OneTouchConfigEntry, OneTouchRuntime

_LOGGER = logging.getLogger(__name__)
_SYNC_INTERVAL = 30
_WAKE_GAP = 5
_RETRY_INTERVAL = 5
_BACKFILL_INTERVAL = 2


async def async_setup_entry(
    hass: HomeAssistant, entry: OneTouchConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up glucose and measurement time for the configured meter."""
    glucose = OneTouchGlucoseSensor(entry.runtime_data)
    async_add_entities(
        [
            glucose,
            OneTouchMeasurementTime(glucose),
            OneTouchJournalStatus(entry.runtime_data),
            OneTouchRecordDiagnostic(entry.runtime_data, SensorEntityDescription(
                key="battery_voltage",
                translation_key="battery_voltage",
                device_class=SensorDeviceClass.VOLTAGE,
                native_unit_of_measurement=UnitOfElectricPotential.VOLT,
                suggested_display_precision=3,
                state_class=SensorStateClass.MEASUREMENT,
                entity_category=EntityCategory.DIAGNOSTIC,
            )),
            OneTouchRecordDiagnostic(entry.runtime_data, SensorEntityDescription(
                key="battery_level",
                translation_key="battery_level",
                device_class=SensorDeviceClass.BATTERY,
                native_unit_of_measurement=PERCENTAGE,
                state_class=SensorStateClass.MEASUREMENT,
                entity_category=EntityCategory.DIAGNOSTIC,
            )),
            OneTouchRecordDiagnostic(entry.runtime_data, SensorEntityDescription(
                key="battery_raw",
                translation_key="battery_raw",
                icon="mdi:battery-unknown",
                entity_category=EntityCategory.DIAGNOSTIC,
            )),
            OneTouchRecordDiagnostic(entry.runtime_data, SensorEntityDescription(
                key="record_status",
                translation_key="record_status",
                device_class=SensorDeviceClass.ENUM,
                options=["accepted", "flagged", "unverified", "missing_time", "out_of_range"],
                entity_category=EntityCategory.DIAGNOSTIC,
            )),
        ]
    )


class OneTouchGlucoseSensor(RestoreSensor):
    """Keep the last result visible when the meter is sleeping."""

    _attr_device_class = SensorDeviceClass.BLOOD_GLUCOSE_CONCENTRATION
    _attr_native_unit_of_measurement = UnitOfBloodGlucoseConcentration.MILLIMOLE_PER_LITER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "glucose"

    def __init__(self, runtime: OneTouchRuntime) -> None:
        self._runtime = runtime
        self._address = runtime.address
        self._adapter = runtime.adapter
        self._attr_unique_id = f"{self._address}_glucose"
        self.measurement_signal = runtime.signal
        self.measured_at: datetime | None = None
        self._attr_device_info = runtime.device_info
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
            if measured_at := self._attr_extra_state_attributes.get("measured_at"):
                self.measured_at = parse_datetime(measured_at)
        self._apply_latest()
        async_dispatcher_send(self.hass, self.measurement_signal)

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
        self._runtime.rssi = info.rssi
        self._next_sync = now + _SYNC_INTERVAL
        self._task = self._runtime.entry.async_create_background_task(
            self.hass, self._async_sync(), "read OneTouch glucose", eager_start=False
        )

    async def _async_sync(self) -> None:
        """Collect a batch and publish the most recently recorded usable reading."""
        journal = self._runtime.journal
        try:
            if (device := self._runtime.ble_device()) is None:
                return
            time_zone = ZoneInfo(self.hass.config.time_zone)
            try:
                async with async_meter(device) as (meter, client):
                    await journal.async_collect(meter, time_zone)
                    if journal.scan is None:
                        # Commit original times before an optional clock write.
                        await journal.async_save()
                    await self._runtime.async_read_settings(meter, time_zone)
                    if self._runtime.identity is None:
                        self._runtime.identity = await async_read_identification(client)
            except (BleakError, ProtocolError, TimeoutError, OSError) as exc:
                self._next_sync = monotonic() + _RETRY_INTERVAL
                message = str(exc) or type(exc).__name__
                if message != self._last_error:
                    _LOGGER.warning("OneTouch Bluetooth sync failed: %s", message)
                    self._last_error = message
            else:
                self._last_error = None
                if journal.scan is None:
                    self._runtime.last_sync = datetime.now(UTC)
                if journal.scan is not None:
                    self._next_sync = monotonic() + _BACKFILL_INTERVAL

            await journal.async_save()
            if self._apply_latest():
                self.async_write_ha_state()
            async_dispatcher_send(self.hass, self.measurement_signal)
        finally:
            self._last_seen = monotonic()
            self._task = None

    @callback
    def _apply_latest(self) -> bool:
        if (item := self._runtime.journal.latest) is None:
            return False
        reading = item.record.reading
        measured_at = item.measured_at
        value = round(reading.mg_dl / 18.0182, 1)
        attributes = {
            "measured_at": measured_at.isoformat(),
            "record_id": reading.record_id,
        }
        if self.native_value == value and self.extra_state_attributes == attributes:
            return False
        self._attr_native_value = value
        self._attr_extra_state_attributes = attributes
        self.measured_at = measured_at
        return True


class OneTouchMeasurementTime(SensorEntity):
    """Expose the actual reading time as a timestamp on the dashboard."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "measurement_time"

    def __init__(self, glucose: OneTouchGlucoseSensor) -> None:
        self._glucose = glucose
        self._attr_unique_id = f"{glucose.unique_id}_measurement_time"
        self._attr_device_info = glucose.device_info

    @property
    def native_value(self) -> datetime | None:
        return self._glucose.measured_at

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._glucose.measurement_signal, self.async_write_ha_state
            )
        )


class OneTouchJournalStatus(SensorEntity):
    """Expose archive progress and read-only meter settings."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "journal_status"

    def __init__(self, runtime: OneTouchRuntime) -> None:
        self._runtime = runtime
        self._attr_unique_id = f"{runtime.address}_journal_status"
        self._attr_device_info = runtime.device_info

    @property
    def native_value(self) -> int:
        return len(self._runtime.journal.records)

    @property
    def extra_state_attributes(self) -> dict[str, int | float | str | None]:
        runtime = self._runtime
        scan = runtime.journal.scan
        completed = runtime.journal.completed
        limits = runtime.range_mg_dl
        return {
            "last_complete_sync": runtime.last_sync.isoformat() if runtime.last_sync else None,
            "rssi_dbm": runtime.rssi,
            "meter_records": scan.snapshot.count if scan else completed.count if completed else None,
            "remaining_in_snapshot": scan.snapshot.count - scan.index if scan else 0,
            "clock_offset_seconds": runtime.clock_offset,
            "last_clock_sync": runtime.last_clock_sync.isoformat() if runtime.last_clock_sync else None,
            "range_low_mg_dl": limits[0] if limits else None,
            "range_high_mg_dl": limits[1] if limits else None,
            **(runtime.identity or {}),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._runtime.signal, self.async_write_ha_state
            )
        )


class OneTouchRecordDiagnostic(SensorEntity):
    """Describe the actual head of memory independently of the glucose sensor."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: OneTouchRuntime, description: SensorEntityDescription) -> None:
        self._runtime = runtime
        self.entity_description = description
        self._attr_unique_id = f"{runtime.address}_{description.key}"
        self._attr_device_info = runtime.device_info

    @property
    def native_value(self) -> float | str | None:
        item = self._runtime.journal.head
        if item is None:
            return None
        reading = item.record.reading
        if self.entity_description.key == "battery_voltage":
            mv = reading.battery_mv
            return mv / 1000 if mv is not None else None
        if self.entity_description.key == "battery_level":
            return reading.battery_percent
        if self.entity_description.key == "battery_raw":
            return reading.battery_raw
        return item.record.status

    @property
    def extra_state_attributes(self) -> dict[str, int | str | None]:
        item = self._runtime.journal.head
        if item is None:
            return {}
        reading = item.record.reading
        attributes = {
            "record_id": reading.record_id,
            "measured_at": item.measured_at.isoformat() if reading.meter_seconds else None,
        }
        if self.entity_description.key == "battery_raw":
            return {**attributes, "index_extra_hex": reading.index_extra}
        if self.entity_description.key != "record_status":
            return {**attributes, "source": "estimated_cr2032"}
        flags = item.record.flags
        return {
            **attributes,
            "flags_hex": flags.hex() if flags is not None else None,
            "status_byte_0": flags[0] if flags is not None else None,
            "status_word_3_4": int.from_bytes(flags[3:], "little") if flags is not None else None,
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._runtime.signal, self.async_write_ha_state
            )
        )
