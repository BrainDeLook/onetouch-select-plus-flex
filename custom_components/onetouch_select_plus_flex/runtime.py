"""Share storage, device identity and telemetry across the OneTouch entities."""

from datetime import datetime
from time import monotonic
from zoneinfo import ZoneInfo

from bleak.backends.device import BLEDevice

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.storage import Store

from .const import CONF_ADAPTER, CONF_SYNC_CLOCK, DOMAIN, NAME
from .history import Journal
from .protocol import OneTouchProtocol, ProtocolError

_CLOCK_TOLERANCE = 10
_LIMIT_REFRESH_INTERVAL = 3600

type OneTouchConfigEntry = ConfigEntry[OneTouchRuntime]


def journal_store(hass: HomeAssistant, entry_id: str) -> Store[dict]:
    """Open the per-entry storage used for the measurement archive."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.journal", private=True, atomic_writes=True)


class OneTouchRuntime:
    """Provide one meter's live session state and persistent archive."""

    def __init__(self, hass: HomeAssistant, entry: OneTouchConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        self.adapter: str | None = entry.data.get(CONF_ADAPTER)
        self.journal = Journal(journal_store(hass, entry.entry_id))
        self.signal = f"{DOMAIN}_{entry.entry_id}_updated"
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            connections={(CONNECTION_BLUETOOTH, self.address)},
            manufacturer="LifeScan",
            model=NAME,
            name=NAME,
        )
        self.rssi: int | None = None
        self.last_sync: datetime | None = None
        self.clock_offset: int | None = None
        self.last_clock_sync: datetime | None = None
        self.range_mg_dl: tuple[int, int] | None = None
        self.identity: dict[str, str] | None = None
        self._limits_after = 0.0

    def ble_device(self) -> BLEDevice | None:
        if self.adapter is None:
            return bluetooth.async_ble_device_from_address(self.hass, self.address)
        return next(
            (
                item.ble_device
                for item in bluetooth.async_scanner_devices_by_address(
                    self.hass, self.address
                )
                if item.scanner.source == self.adapter
            ),
            None,
        )

    async def async_read_settings(self, meter: OneTouchProtocol, zone: ZoneInfo) -> None:
        """Check the device clock and settings after collecting the history batch."""
        meter_time = await meter.read_clock()
        now = datetime.now(zone)
        self.clock_offset = round((meter_time - now.replace(tzinfo=None)).total_seconds())
        if (
            self.entry.options.get(CONF_SYNC_CLOCK, False)
            and self.journal.scan is None
            and abs(self.clock_offset) > _CLOCK_TOLERANCE
        ):
            await meter.set_clock(now.replace(tzinfo=None))
            confirmed = await meter.read_clock()
            check_time = datetime.now(zone)
            self.clock_offset = round(
                (confirmed - check_time.replace(tzinfo=None)).total_seconds()
            )
            if abs(self.clock_offset) > _CLOCK_TOLERANCE:
                raise ProtocolError("OneTouch did not confirm the clock correction")
            self.last_clock_sync = check_time
        if monotonic() >= self._limits_after:
            self.range_mg_dl = await meter.read_limits()
            self._limits_after = monotonic() + _LIMIT_REFRESH_INTERVAL
