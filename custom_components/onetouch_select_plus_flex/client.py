"""Read a OneTouch result over a Home Assistant Bluetooth connection."""

import asyncio

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import NAME
from .protocol import NOTIFY_UUID, WRITE_UUID, OneTouchProtocol, ProtocolError, Reading


async def async_read_latest(device: BLEDevice) -> Reading | None:
    """Open GATT, read the newest usable record, and release the adapter slot."""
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
            return await protocol.latest_reading()
        finally:
            await client.disconnect()
