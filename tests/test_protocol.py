"""Replay OneTouch BLE exchanges without requiring Home Assistant or a meter."""

import importlib.util
from binascii import crc_hqx
from datetime import datetime
from pathlib import Path
from struct import pack
import sys
import unittest

component = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "onetouch_select_plus_flex"
)
spec = importlib.util.spec_from_file_location("onetouch_protocol", component / "protocol.py")
protocol = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = protocol
spec.loader.exec_module(protocol)


def response(payload: bytes) -> bytes:
    """Build a successful reply to a read request."""
    frame = bytes((0x02, 8 + len(payload), 0x00, 0x04, 0x06)) + payload + b"\x03"
    return frame + crc_hqx(frame, 0xFFFF).to_bytes(2, "little")


class MeterReplay(unittest.IsolatedAsyncioTestCase):
    """Verify requests, acknowledgements, decoded readings and failures."""

    def replay(self, exchanges):
        steps = iter(exchanges)

        async def write(data):
            expected_write, notifications = next(steps)
            self.assertEqual(data, expected_write)
            for notification in notifications:
                meter.notification(None, bytearray(notification))

        meter = protocol.OneTouchProtocol(write)
        self.addCleanup(lambda: self.assertEqual(list(steps), []))
        return meter

    def test_published_crc_fixture(self):
        # Captured time request in ONETOUCH-20-001B-EN, section 5.
        self.assertEqual(crc_hqx(bytes.fromhex("02 09 00 04 20 02 03"), 0xFFFF), 0xC3F9)

    async def test_empty_memory(self):
        meter = self.replay([
            (bytes.fromhex("01 02 09 00 04 27 00 03 0b 20"),
             [b"\x81", b"\x01" + response(b"\x00\x00")]),
            (b"\x81", []),
        ])
        self.assertIsNone(await meter.latest_reading())

    async def test_latest_valid_reading_after_flagged_record(self):
        bad_record = pack("<IH5s", 1, 120, b"\x01" + bytes(4))
        good_record = response(pack("<IH5s", 1, 168, bytes(5)))
        meter = self.replay([
            (bytes.fromhex("01 02 09 00 04 27 00 03 0b 20"),
             [b"\x81", b"\x01" + response(pack("<H", 2))]),
            (b"\x81", []),
            (bytes.fromhex("01 02 0a 00 04 0a 02 06 03 de 58"),
             [b"\x81", b"\x01" + response(pack("<I", 10))]),
            (b"\x81", []),
            (bytes.fromhex("01 02 0a 00 04 b3 0a 00 03 7f 59"),
             [b"\x81", b"\x01" + response(bad_record)]),
            (b"\x81", []),
            (bytes.fromhex("01 02 0a 00 04 b3 09 00 03 2f 00"),
             [b"\x81", b"\x02" + good_record[:12]]),
            (b"\x82", [b"\x41" + good_record[12:]]),
            (b"\x81", []),
        ])
        reading = await meter.latest_reading()
        self.assertEqual(reading, protocol.Reading(9, 168, 1))
        self.assertEqual(reading.local_time, datetime(2000, 1, 1, 0, 0, 1))

    async def test_invalid_crc(self):
        corrupted = response(b"\x00\x00")[:-1] + b"\x00"
        meter = self.replay([
            (bytes.fromhex("01 02 09 00 04 27 00 03 0b 20"),
             [b"\x81", b"\x01" + corrupted]),
            (b"\x81", []),
        ])
        with self.assertRaisesRegex(protocol.ProtocolError, "Invalid OneTouch response frame"):
            await meter.latest_reading()

    async def test_indexed_record_has_separate_flags(self):
        frame = response(pack("<HxHIH5s", 0, 9, 15, 168, bytes.fromhex("0000d70a00")))
        meter = self.replay([
            (bytes.fromhex("01 02 0c 00 04 31 02 00 00 00 03 a9 55"),
             [b"\x81", b"\x02" + frame[:19]]),
            (b"\x82", [b"\x41" + frame[19:]]),
            (b"\x81", []),
        ])
        row = await meter.read_by_index(0)
        self.assertEqual(row, protocol.Reading(9, 168, 15))
        self.assertEqual(row.index_extra, "000000d70a00")
        self.assertEqual(row.battery_raw, 2775)
        self.assertTrue(protocol.MeterRecord(row, bytes(5)).usable)

    def test_all_status_bytes_exclude_reading(self):
        row = protocol.Reading(1, 120, 10)
        for i in range(5):
            flags = bytearray(5)
            flags[i] = 1
            record = protocol.MeterRecord(row, bytes(flags))
            self.assertEqual(record.status, "flagged")
            self.assertFalse(record.usable)
        self.assertEqual(protocol.MeterRecord(row, None).status, "unverified")
        self.assertEqual(protocol.MeterRecord(protocol.Reading(1, 120, 0), bytes(5)).status, "missing_time")
        for value in (0, 19, 601):
            record = protocol.MeterRecord(protocol.Reading(1, value, 10), bytes(5))
            self.assertEqual(record.status, "out_of_range")

    async def test_set_clock_ack_and_read_back(self):
        meter = self.replay([
            (bytes.fromhex("01 02 0d 00 04 20 01 01 00 00 00 03 8e 42"),
             [b"\x81", b"\x01" + bytes.fromhex("02 08 00 04 06 03 78 c1")]),
            (b"\x81", []),
            (bytes.fromhex("01 02 09 00 04 20 02 03 f9 c3"),
             [b"\x81", b"\x01" + response(pack("<I", 1))]),
            (b"\x81", []),
        ])
        now = datetime(2000, 1, 1, 0, 0, 1)
        await meter.set_clock(now)
        self.assertEqual(await meter.read_clock(), now)


class BatteryTest(unittest.TestCase):
    def test_missing_and_implausible_values(self):
        self.assertIsNone(protocol.Reading(1, 100, 1).battery_percent)
        for mv in (0, 1799, 3401, 65535):
            row = protocol.Reading(1, 100, 1, pack("<3xHx", mv).hex())
            self.assertEqual(row.battery_raw, mv)
            self.assertIsNone(row.battery_mv)
            self.assertIsNone(row.battery_percent)

    def test_cr2032_estimates(self):
        for mv, level in [(2400, 0), (2600, 0), (2714, 11), (2800, 20),
                          (2850, 35), (2900, 50), (2950, 80), (3100, 100)]:
            row = protocol.Reading(1, 100, 1, pack("<3xHx", mv).hex())
            self.assertEqual(row.battery_mv, mv)
            self.assertEqual(row.battery_percent, level)
            self.assertEqual(level <= protocol.LOW_BATTERY_PERCENT, mv <= 2800)

    def test_monotonic_bounded_estimate(self):
        levels = [
            protocol.Reading(1, 100, 1, pack("<3xHx", mv).hex()).battery_percent
            for mv in range(1800, 3401)
        ]
        self.assertEqual(sorted(levels), levels)
        self.assertEqual((levels[0], levels[-1]), (0, 100))
