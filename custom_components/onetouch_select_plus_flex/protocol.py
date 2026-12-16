"""Read records over the OneTouch BLE UART protocol.

Wire format references: AppiaGlucometers Protocol and Bleuart (Select Plus Flex)
and xDrip VerioHelper (matching UART, read-by-ID payload and mg/dL units).
"""

import asyncio
from binascii import crc_hqx
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise
from struct import unpack_from

WRITE_UUID = "af9df7a2-e595-11e3-96b4-0002a5d5c51b"
NOTIFY_UUID = "af9df7a3-e595-11e3-96b4-0002a5d5c51b"
METER_EPOCH = datetime(2000, 1, 1)
MAX_RECORDS = 500
RECORDS_TO_CHECK = 15
LOW_BATTERY_PERCENT = 20
# Approximate operating range under meter load, not a manufacturer capacity table.
_CR2032_CURVE = ((2600, 0), (2800, 20), (2900, 50), (2950, 80), (3000, 100))


class ProtocolError(Exception):
    """The meter did not return a valid response."""


@dataclass(frozen=True)
class Reading:
    """A glucose record decoded from the meter."""

    record_id: int
    mg_dl: int
    meter_seconds: int
    # Index-only bytes are absent from B3 responses and do not identify a record.
    index_extra: str | None = field(default=None, compare=False)

    @property
    def battery_raw(self) -> int | None:
        """Uncalibrated field at offsets 13-14 of the 31 02 response."""
        if self.index_extra is None:
            return None
        return int.from_bytes(bytes.fromhex(self.index_extra)[3:5], "little")

    @property
    def battery_mv(self) -> int | None:
        """Interpret the index field only within a plausible CR2032 range."""
        value = self.battery_raw
        return value if value is not None and 1800 <= value <= 3400 else None

    @property
    def battery_percent(self) -> int | None:
        """Estimate relative battery level at measurement time."""
        mv = self.battery_mv
        if mv is None:
            return None
        if mv <= _CR2032_CURVE[0][0]:
            return 0
        for (lo, start), (hi, end) in pairwise(_CR2032_CURVE):
            if mv <= hi:
                return round(start + (mv - lo) * (end - start) / (hi - lo))
        return 100

    @property
    def local_time(self) -> datetime:
        """Return the meter's wall clock time without a time zone."""
        return METER_EPOCH + timedelta(seconds=self.meter_seconds)

    @property
    def key(self) -> str:
        """Identify a record even when the 16-bit counter wraps."""
        return f"{self.record_id}:{self.meter_seconds}:{self.mg_dl}"


@dataclass(frozen=True)
class MeterRecord:
    """A stored record and its verified status from the read-by-ID reply."""

    reading: Reading
    flags: bytes | None

    @property
    def status(self) -> str:
        if self.flags is None:
            return "unverified"
        if any(self.flags):
            return "flagged"
        if not self.reading.meter_seconds:
            return "missing_time"
        if not 20 <= self.reading.mg_dl <= 600:
            return "out_of_range"
        return "accepted"

    @property
    def usable(self) -> bool:
        return self.status == "accepted"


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

    async def record_count(self) -> int:
        """Read the number of records available by index."""
        count = int.from_bytes(await self._read(b"\x27\x00", 2), "little")
        if count > MAX_RECORDS:
            raise ProtocolError("Invalid OneTouch stored record count")
        return count

    async def latest_id(self) -> int:
        """Read the meter's record counter."""
        return int.from_bytes(await self._read(b"\x0a\x02\x06", 4), "little")

    async def read_by_index(self, index: int) -> Reading:
        """Read the record at a position in the meter's memory, newest first."""
        payload = await self._read(
            b"\x31\x02" + index.to_bytes(2, "little") + b"\x00", 16
        )
        returned_index, record_id, seconds, value = unpack_from("<HxHIH", payload)
        if returned_index != index:
            raise ProtocolError("OneTouch returned a different record index")
        # These replies also contain model-specific metadata. Use read-by-ID
        # for status: the last five bytes here differ even on normal readings.
        return Reading(record_id, value, seconds, (payload[2:3] + payload[11:]).hex())

    async def read_by_id(self, record_id: int) -> MeterRecord | None:
        """Read a record along with its five status bytes."""
        payload = await self._read(
            b"\xb3" + record_id.to_bytes(2, "little"), 11, allow_empty=True
        )
        if not payload:
            return None
        meter_seconds, mg_dl = unpack_from("<IH", payload)
        return MeterRecord(Reading(record_id, mg_dl, meter_seconds), payload[6:])

    async def read_clock(self) -> datetime:
        """Read the device clock without changing it."""
        seconds = int.from_bytes(await self._read(b"\x20\x02", 4), "little")
        return METER_EPOCH + timedelta(seconds=seconds)

    async def set_clock(self, local_time: datetime) -> None:
        """Set the meter clock from a local wall-clock timestamp."""
        seconds = int((local_time - METER_EPOCH).total_seconds())
        await self._read(b"\x20\x01" + seconds.to_bytes(4, "little"), 0)

    async def read_limits(self) -> tuple[int, int]:
        """Read the low and high range settings in the meter's wire units."""
        low = await self._read(b"\x0a\x02\x09", 4)
        high = await self._read(b"\x0a\x02\x0a", 4)
        return int.from_bytes(low[:2], "little"), int.from_bytes(high[:2], "little")

    async def latest_reading(self) -> Reading | None:
        """Read the newest supported blood sample, ignoring invalid records."""
        count = await self.record_count()
        if not count:
            return None
        latest_id = await self.latest_id()
        for offset in range(min(count, RECORDS_TO_CHECK)):
            record_id = (latest_id - offset) & 0xFFFF
            record = await self.read_by_id(record_id)
            if record is not None and record.usable:
                return record.reading
        return None
