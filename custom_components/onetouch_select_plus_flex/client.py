"""Read a OneTouch result over a Home Assistant Bluetooth connection."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import NAME
from .protocol import NOTIFY_UUID, WRITE_UUID, OneTouchProtocol, ProtocolError, Reading

_IDENTIFICATION_UUIDS = {
    "system_id": "2a23",
    "hardware_version": "2a27",
    "manufacturer": "2a29",
    "model": "2a24",
    "serial_number": "2a25",
    "firmware_version": "2a26",
    "software_version": "2a28",
}


@asynccontextmanager
async def async_meter(
    device: BLEDevice,
) -> AsyncIterator[tuple[OneTouchProtocol, BleakClientWithServiceCache]]:
    """Open one protocol session and release its adapter slot."""
    async with asyncio.timeout(45):
        client = await establish_connection(
            BleakClientWithServiceCache, device, device.name or NAME, max_attempts=1
        )
        try:
            characteristic = client.services.get_characteristic(WRITE_UUID)
            if characteristic is None:
                raise ProtocolError("OneTouch write characteristic is missing")

            async def write(data: bytes) -> None:
                await client.write_gatt_char(
                    characteristic,
                    data,
                    response="write-without-response" not in characteristic.properties,
                )

            protocol = OneTouchProtocol(write)
            await client.start_notify(NOTIFY_UUID, protocol.notification)
            yield protocol, client
        finally:
            await client.disconnect()


async def async_read_latest(device: BLEDevice) -> Reading | None:
    """Read the newest usable record while validating the connection."""
    async with async_meter(device) as (meter, _):
        return await meter.latest_reading()


async def async_read_identification(client: BleakClientWithServiceCache) -> dict[str, str]:
    """Read fields offered by the meter's Device Information service."""
    identity = {}
    for field, identifier in _IDENTIFICATION_UUIDS.items():
        uuid = f"0000{identifier}-0000-1000-8000-00805f9b34fb"
        characteristic = client.services.get_characteristic(uuid)
        if characteristic is None or "read" not in characteristic.properties:
            continue
        try:
            data = await client.read_gatt_char(characteristic)
        except BleakError:
            continue
        if field == "system_id":
            if len(data) == 8:
                identity[field] = data.hex()
            continue
        if value := data.decode("utf-8", errors="replace").strip("\x00 "):
            identity[field] = value
    return identity
