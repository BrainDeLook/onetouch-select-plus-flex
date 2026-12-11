"""Read records over the OneTouch BLE UART protocol.

Wire format references: AppiaGlucometers Protocol and Bleuart (Select Plus Flex)
and xDrip VerioHelper (matching UART, read-by-ID payload and mg/dL units).
"""

import asyncio
from binascii import crc_hqx
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from struct import unpack_from

WRITE_UUID = "af9df7a2-e595-11e3-96b4-0002a5d5c51b"
NOTIFY_UUID = "af9df7a3-e595-11e3-96b4-0002a5d5c51b"
METER_EPOCH = 946684799
MAX_RECORDS = 500
RECORDS_TO_CHECK = 15


class ProtocolError(Exception):
    """The meter did not return a valid response."""


@dataclass(frozen=True)
class Reading:
    """A glucose record decoded from the meter."""

    record_id: int
    mg_dl: int
    meter_seconds: int

    @property
    def local_time(self) -> datetime:
        """Return the meter's wall clock time without a time zone."""
        return datetime.fromtimestamp(self.meter_seconds + METER_EPOCH, tz=UTC).replace(
            tzinfo=None
        )


class OneTouchProtocol:
    """Serialize a single connection's read requests and acknowledge responses."""

    def __init__(self, write: Callable[[bytes], Awaitable[None]]) -> None:
        self._write = write
        self._notifications: asyncio.Queue[bytes] = asyncio.Queue()

    def notification(self, _characteristic: object, data: bytearray) -> None:
        """Queue a notification received during the active GATT connection."""
        self._notifications.put_nowait(bytes(data))

    async def _read(
        self, command: bytes, expected_size: int, *, allow_empty: bool = False
    ) -> bytes:
        # All supported read commands fit in one BLE UART fragment.
        frame = bytes((0x02, len(command) + 7, 0x00, 0x04)) + command + b"\x03"
        request = b"\x01" + frame + crc_hqx(frame, 0xFFFF).to_bytes(2, "little")
        async with asyncio.timeout(5):
            await self._write(request)
            if await self._notifications.get() != b"\x81":
                raise ProtocolError("Missing OneTouch request acknowledgement")

            fragment = await self._notifications.get()
            if not fragment or fragment[0] not in (0x01, 0x02):
                raise ProtocolError("Invalid first OneTouch response fragment")

            fragments_remaining = fragment[0]
            response = bytearray(fragment[1:])
            await self._write(bytes((0x80 | fragments_remaining,)))
            if fragments_remaining == 2:
                fragment = await self._notifications.get()
                if not fragment or fragment[0] != 0x41:
                    raise ProtocolError("Invalid final OneTouch response fragment")
                response.extend(fragment[1:])
                await self._write(b"\x81")

        if (
            len(response) < 8
            or response[0] != 0x02
            or int.from_bytes(response[1:3], "little") != len(response)
            or response[3] != 0x04
            or response[-3] != 0x03
            or crc_hqx(response[:-2], 0xFFFF)
            != int.from_bytes(response[-2:], "little")
        ):
            raise ProtocolError("Invalid OneTouch response frame")
        if response[4] != 0x06:
            raise ProtocolError(
                f"OneTouch rejected a read request (status {response[4]:02x})"
            )

        payload = bytes(response[5:-3])
        if len(payload) != expected_size and not (allow_empty and not payload):
            raise ProtocolError("Unexpected OneTouch payload size")
        return payload

    async def latest_reading(self) -> Reading | None:
        """Read the newest supported blood sample, ignoring invalid records."""
        payload = await self._read(b"\x27\x00", 2)
        count = int.from_bytes(payload, "little")
        if count == 0:
            return None
        if count > MAX_RECORDS:
            raise ProtocolError("Invalid OneTouch stored record count")

        payload = await self._read(b"\x0a\x02\x06", 4)
        latest_id = int.from_bytes(payload, "little")
        for offset in range(min(count, RECORDS_TO_CHECK)):
            record_id = (latest_id - offset) & 0xFFFF
            payload = await self._read(
                b"\xb3" + record_id.to_bytes(2, "little"), 11, allow_empty=True
            )
            if payload:
                meter_seconds, mg_dl = unpack_from("<IH", payload)
                # The shared LifeScan read-by-ID response carries sample flags
                # after the value. Only ordinary unflagged measurements qualify.
                if not any(payload[6:]) and meter_seconds > 0 and 20 <= mg_dl <= 600:
                    return Reading(record_id, mg_dl, meter_seconds)
        return None
