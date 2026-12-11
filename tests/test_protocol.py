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
        self.assertEqual(reading.local_time, datetime(2000, 1, 1))

    async def test_invalid_crc(self):
        corrupted = response(b"\x00\x00")[:-1] + b"\x00"
        meter = self.replay([
            (bytes.fromhex("01 02 09 00 04 27 00 03 0b 20"),
             [b"\x81", b"\x01" + corrupted]),
            (b"\x81", []),
        ])
        with self.assertRaisesRegex(protocol.ProtocolError, "Invalid OneTouch response frame"):
            await meter.latest_reading()
