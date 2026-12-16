"""Verify archive checkpoints, clock timestamps and resets without HA installed."""

from copy import deepcopy
from datetime import UTC, timedelta, timezone
from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType
import unittest

root = Path(__file__).resolve().parents[1]
package = ModuleType("onetouch_history_test")
package.__path__ = [str(root / "custom_components" / "onetouch_select_plus_flex")]
sys.modules[package.__name__] = package
history = import_module(f"{package.__name__}.history")
protocol = import_module(f"{package.__name__}.protocol")

MOSCOW = timezone(timedelta(hours=3))


class MemoryStore:
    data = None

    async def async_save(self, data):
        self.data = deepcopy(data)

    async def async_load(self):
        return deepcopy(self.data)


class ReplayMeter:
    def __init__(self, rows):
        self.rows = rows
        self.fail_index = None
        self.indices = []

    async def record_count(self):
        return len(self.rows)

    async def latest_id(self):
        return self.rows[0].reading.record_id

    async def read_by_index(self, index):
        if index == self.fail_index:
            raise TimeoutError
        self.indices.append(index)
        return self.rows[index].reading

    async def read_by_id(self, record_id):
        return next(item for item in self.rows if item.reading.record_id == record_id)


class JournalTest(unittest.IsolatedAsyncioTestCase):
    async def test_full_meter_with_500_records_imports_in_bounded_batches(self):
        journal = history.Journal(MemoryStore())
        meter = ReplayMeter([
            protocol.MeterRecord(protocol.Reading(index, 100, index), bytes(5))
            for index in range(500, 0, -1)
        ])
        for _ in range(32):
            await journal.async_collect(meter, MOSCOW)
        self.assertIsNone(journal.scan)
        self.assertEqual(len(journal.records), 500)
        self.assertEqual(journal.latest.record.reading.record_id, 500)

    async def test_resumes_oldest_unread_after_a_new_measurement(self):
        journal = history.Journal(MemoryStore())
        rows = [
            protocol.MeterRecord(protocol.Reading(index, 100, index), bytes(5))
            for index in range(50, 0, -1)
        ]
        meter = ReplayMeter(rows)
        await journal.async_collect(meter, MOSCOW)
        self.assertEqual(len(journal.records), 16)

        fresh = protocol.MeterRecord(protocol.Reading(51, 101, 51), bytes(5))
        meter.rows = [fresh, *rows]
        meter.indices.clear()
        await journal.async_collect(meter, MOSCOW)
        self.assertEqual(meter.indices[:3], [0, 1, 17])
        self.assertEqual(len(journal.records), 31)
        self.assertEqual(journal.latest.record, fresh)

    async def test_retry_resumes_incomplete_batch_after_restart(self):
        store = MemoryStore()
        journal = history.Journal(store)
        rows = [
            protocol.MeterRecord(protocol.Reading(index, 100, index), bytes(5))
            for index in range(20, 0, -1)
        ]
        meter = ReplayMeter(rows)
        meter.fail_index = 4
        with self.assertRaises(TimeoutError):
            await journal.async_collect(meter, MOSCOW)
        await journal.async_save()

        journal = history.Journal(store)
        await journal.async_load()
        meter.fail_index = None
        meter.indices.clear()
        await journal.async_collect(meter, MOSCOW)
        self.assertIsNone(journal.scan)
        self.assertEqual(meter.indices[:2], [0, 4])
        self.assertEqual(len(journal.records), 20)
        self.assertEqual(journal.latest.record.reading.record_id, 20)
        self.assertEqual(
            journal.latest.measured_at.isoformat(), "2000-01-01T00:00:20+03:00"
        )

    async def test_new_records_order_and_preserve_archive_on_empty_meter(self):
        store = MemoryStore()
        journal = history.Journal(store)
        first = protocol.MeterRecord(protocol.Reading(1, 120, 10), bytes(5))
        second = protocol.MeterRecord(protocol.Reading(2, 110, 30), bytes(5))
        flagged = protocol.MeterRecord(protocol.Reading(3, 0, 20), bytes([1, 0, 0, 0, 0]))
        meter = ReplayMeter([first])
        await journal.async_collect(meter, MOSCOW)

        meter.rows = [flagged, second, first]
        await journal.async_collect(meter, MOSCOW)
        self.assertEqual(journal.latest.record, second)
        self.assertFalse(journal.records[flagged.reading.key].record.usable)
        self.assertEqual(len(journal.records), 3)

        meter.rows = []
        await journal.async_collect(meter, UTC)
        await journal.async_save()
        journal = history.Journal(store)
        await journal.async_load()
        self.assertEqual(len(journal.records), 3)
        self.assertEqual(journal.latest.record, second)
        self.assertEqual(journal.completed.count, 0)

        reset_number = protocol.MeterRecord(protocol.Reading(1, 118, 100), bytes(5))
        meter.rows = [reset_number]
        await journal.async_collect(meter, MOSCOW)
        self.assertEqual(len(journal.records), 4)
        self.assertEqual(journal.latest.record, reset_number)

    async def test_old_archive_enrichment_survives_disconnect(self):
        store = MemoryStore()
        journal = history.Journal(store)
        rows = [protocol.MeterRecord(protocol.Reading(i, 100, i), bytes(5)) for i in (3, 2, 1)]
        await journal.async_collect(ReplayMeter(rows), MOSCOW)
        await journal.async_save()
        store.data.pop("indexed_metadata")
        for item in store.data["records"]:
            item.pop("index_extra")
        journal = history.Journal(store)
        await journal.async_load()
        self.assertEqual(journal.latest.record.reading.record_id, 3)
        meter = ReplayMeter([
            protocol.MeterRecord(protocol.Reading(i, 100, i, "0000009a0a00"), bytes(5))
            for i in (3, 2)
        ])
        meter.fail_index = 1
        with self.assertRaises(TimeoutError):
            await journal.async_collect(meter, UTC)
        await journal.async_save()
        restored = history.Journal(store)
        await restored.async_load()
        self.assertEqual(restored.head.record.reading.battery_raw, 2714)
        self.assertEqual(restored.head.measured_at.utcoffset(), timedelta(hours=3))
        meter.fail_index = None
        await restored.async_collect(meter, UTC)
        self.assertEqual(len(restored.records), 3)
        self.assertIsNone(restored.records[rows[-1].reading.key].record.reading.battery_raw)
        await restored.async_collect(ReplayMeter([]), UTC)
        self.assertIsNone(restored.head)
        self.assertEqual(restored.latest.record.reading.record_id, 3)

    async def test_flagged_head_keeps_previous_glucose(self):
        journal = history.Journal(MemoryStore())
        good = protocol.MeterRecord(protocol.Reading(5, 120, 50), bytes(5))
        flagged = protocol.MeterRecord(protocol.Reading(6, 125, 60), bytes.fromhex("0000000100"))
        await journal.async_collect(ReplayMeter([flagged, good]), UTC)
        self.assertEqual(journal.head.record.status, "flagged")
        self.assertEqual(journal.latest.record, good)
