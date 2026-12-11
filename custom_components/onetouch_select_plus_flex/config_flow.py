"""Discover a OneTouch meter and pair it in Home Assistant."""

import asyncio
import re

from bleak.exc import BleakError
from habluetooth.scanner_device import BluetoothScannerDevice
import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .client import async_read_latest
from .const import CONF_ADAPTER, DOMAIN, NAME, SERVICE_UUID
from .pairing import PairingSession
from .protocol import ProtocolError

_MANUAL = "manual"
_PIN = "pin"


class OneTouchConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one entry per meter."""

    VERSION = 1

    def __init__(self) -> None:
        self._address: str
        self._meter_name = NAME
        self._adapter: str
        self._pairing: PairingSession
        self._pair_task: asyncio.Task[str | None] | None = None
        self._progress: asyncio.Task[None]

    async def async_step_user(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """List nearby OneTouch meters without requiring a MAC address."""
        meters = {
            info.address: f"{info.name} ({info.address})"
            for info in bluetooth.async_discovered_service_info(self.hass)
            if (
                info.name.casefold().startswith("onetouch ")
                or SERVICE_UUID in info.service_uuids
            )
            and not self.hass.config_entries.async_entry_for_domain_unique_id(
                DOMAIN, info.address.upper()
            )
        }
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == _MANUAL:
                return await self.async_step_manual()
            if address in meters:
                return await self._select_meter(address, meters[address])

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ADDRESS, default=next(iter(meters), _MANUAL)
                    ): vol.In(meters | {_MANUAL: "MAC"})
                }
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Accept a Bluetooth address if local discovery does not show a name."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
                return await self._select_meter(address, address)
            errors[CONF_ADDRESS] = "invalid_address"
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): str}),
            errors=errors,
        )

    async def async_step_bluetooth(
        self, discovery_info: bluetooth.BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Offer setup for a discovered meter."""
        self.context["title_placeholders"] = {"name": discovery_info.name}
        return await self._select_meter(discovery_info.address, discovery_info.name)

    async def _select_meter(self, address: str, display_name: str) -> ConfigFlowResult:
        self._address = address.upper()
        self._meter_name = display_name
        await self.async_set_unique_id(self._address)
        self._abort_if_unique_id_configured()
        return await self.async_step_confirm()

    async def async_step_reconfigure(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Pair an existing meter again without replacing its entry."""
        entry = self._get_reconfigure_entry()
        self._address = entry.data[CONF_ADDRESS]
        self._meter_name = entry.title
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Wait for the user to put the meter in reach before connecting."""
        errors = {}
        if user_input is not None:
            scanners = bluetooth.async_scanner_devices_by_address(
                self.hass, self._address
            )
            if self.source == SOURCE_RECONFIGURE:
                # Keep an explicitly configured proxy when it is still reachable.
                adapter = self._get_reconfigure_entry().data.get(CONF_ADAPTER)
                for item in scanners:
                    if item.scanner.source == adapter:
                        return await self._start_connection(item)
            for item in scanners:
                if path := self._local_path(item):
                    return await self._start_local_pairing(item.scanner.source, path)
            if len(scanners) == 1:
                self._adapter = scanners[0].scanner.source
                return await self.async_step_proxy()
            if scanners:
                return await self.async_step_adapter()
            errors["base"] = "not_found"

        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": self._meter_name},
            errors=errors,
        )

    async def async_step_adapter(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose the receiver used at the measurement location."""
        scanners = {
            item.scanner.source: item
            for item in bluetooth.async_scanner_devices_by_address(
                self.hass, self._address
            )
        }
        if not scanners:
            return await self.async_step_confirm({})
        if user_input is not None:
            if selection := scanners.get(user_input[CONF_ADAPTER]):
                return await self._start_connection(selection)
        return self.async_show_form(
            step_id="adapter",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ADAPTER, default=next(iter(scanners))
                    ): vol.In({source: item.scanner.name for source, item in scanners.items()})
                }
            ),
        )

    async def _start_connection(
        self, scanner_device: BluetoothScannerDevice
    ) -> ConfigFlowResult:
        self._adapter = scanner_device.scanner.source
        if path := self._local_path(scanner_device):
            return await self._start_local_pairing(self._adapter, path)
        return await self.async_step_proxy()

    @staticmethod
    def _local_path(scanner_device: BluetoothScannerDevice) -> str | None:
        """Find the BlueZ device path in a local scanner result."""
        details = scanner_device.ble_device.details
        if (
            isinstance(details, dict)
            and isinstance(path := details.get("path"), str)
            and path.startswith("/org/bluez/")
        ):
            return path
        return None

    async def _start_local_pairing(self, adapter: str, path: str) -> ConfigFlowResult:
        self._adapter = adapter
        self._pairing = PairingSession(path)
        self._pair_task = self.hass.async_create_background_task(
            self._pairing.pair(), "Pair OneTouch glucose meter"
        )
        self._progress = self.hass.async_create_background_task(
            self._pairing.wait_until_ready(), "Wait for OneTouch PIN"
        )
        return await self.async_step_pair()

    async def async_step_proxy(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Verify GATT access through a proxy that has already bonded the meter."""
        errors: dict[str, str] = {}
        if user_input is not None:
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
                errors["base"] = "not_found"
            else:
                try:
                    await async_read_latest(device)
                except (BleakError, ProtocolError, TimeoutError, OSError):
                    errors["base"] = "proxy_read_failed"
                else:
                    return self._finish()
        return self.async_show_form(
            step_id="proxy",
            description_placeholders={"address": self._address},
            errors=errors,
        )

    async def async_step_pair(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Advance to the PIN form as soon as the meter requests a PIN."""
        if self._progress.done():
            return self.async_show_progress_done(next_step_id="passkey")
        return self.async_show_progress(
            step_id="pair", progress_action="pairing", progress_task=self._progress
        )

    async def async_step_passkey(
        self, user_input: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Send the PIN and finish only after BlueZ confirms pairing."""
        task = self._pair_task
        assert task is not None
        errors: dict[str, str] = {}
        if not task.done():
            if user_input is not None:
                pin = user_input[_PIN].strip()
                if re.fullmatch(r"[0-9]{6}", pin):
                    self._pairing.submit(int(pin))
                    await task
                else:
                    errors[_PIN] = "invalid_pin"
            if not task.done():
                return self.async_show_form(
                    step_id="passkey",
                    data_schema=vol.Schema({vol.Required(_PIN): str}),
                    errors=errors,
                )

        if error := task.result():
            self._pair_task = None
            return self.async_show_form(
                step_id="confirm",
                description_placeholders={"name": self._meter_name},
                errors={"base": error},
            )

        return self._finish()

    def _finish(self) -> ConfigFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data_updates={CONF_ADAPTER: self._adapter}
            )
        return self.async_create_entry(
            title=NAME,
            data={CONF_ADDRESS: self._address, CONF_ADAPTER: self._adapter},
        )
