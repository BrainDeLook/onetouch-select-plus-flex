"""Incrementally collect meter records and keep their original timestamps."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, tzinfo
from typing import TYPE_CHECKING

from .protocol import MeterRecord, OneTouchProtocol, Reading

if TYPE_CHECKING:
    from homeassistant.helpers.storage import Store

_RECORDS_PER_BATCH = 16


@dataclass(frozen=True)
class Snapshot:
    count: int
    latest_id: int
    head: str | None


@dataclass
class Scan:
    snapshot: Snapshot
    index: int = 0
    anchor: str | None = None
    found_latest: bool = False
    resume: Prefix | None = None


@dataclass(frozen=True)
class Prefix:
    """A contiguous prefix already checked before newer readings were added."""

    head: str
    length: int
    found_latest: bool


@dataclass(frozen=True)
class ArchivedRecord:
    record: MeterRecord
    measured_at: datetime


class Journal:
    """Keep immutable records and a checkpoint in Home Assistant storage."""

    def __init__(self, store: Store[dict]) -> None:
        self.store = store
        self.records: dict[str, ArchivedRecord] = {}
        self.completed: Snapshot | None = None
        self.scan: Scan | None = None
        self.latest_key: str | None = None
        self._dirty = False

    async def async_load(self) -> None:
        if (data := await self.store.async_load()) is None:
            return
        for item in data["records"]:
            reading = Reading(**item["reading"], index_extra=item.get("index_extra"))
            flags = item["flags"]
            self.records[reading.key] = ArchivedRecord(
                MeterRecord(reading, bytes.fromhex(flags) if flags is not None else None),
                datetime.fromisoformat(item["measured_at"]),
            )
        self.latest_key = data["latest_key"]
        # Revisit the remaining meter memory once for pre-0.5 archives.
        # Keep the entire archive and latest usable result throughout the scan.
        if not data.get("indexed_metadata"):
            return
        if completed := data["completed"]:
            self.completed = Snapshot(**completed)
        if scan := data["scan"]:
            resume = scan["resume"]
            self.scan = Scan(
                Snapshot(**scan["snapshot"]),
                scan["index"],
                scan["anchor"],
                scan["found_latest"],
                Prefix(**resume) if resume else None,
            )

    async def async_save(self) -> None:
        if not self._dirty:
            return
        await self.store.async_save(
            {
                "indexed_metadata": True,
                "records": [
                    {
                        "reading": {
                            "record_id": item.record.reading.record_id,
                            "mg_dl": item.record.reading.mg_dl,
                            "meter_seconds": item.record.reading.meter_seconds,
                        },
                        "index_extra": item.record.reading.index_extra,
                        "flags": item.record.flags.hex() if item.record.flags is not None else None,
                        "measured_at": item.measured_at.isoformat(),
                    }
                    for item in self.records.values()
                ],
                "completed": asdict(self.completed) if self.completed else None,
                "scan": asdict(self.scan) if self.scan else None,
                "latest_key": self.latest_key,
            }
        )
        self._dirty = False

    @property
    def head(self) -> ArchivedRecord | None:
        """Newest meter entry, including rejected results."""
        snapshot = self.scan.snapshot if self.scan else self.completed
        return self.records.get(snapshot.head) if snapshot and snapshot.head else None

    @property
    def latest(self) -> ArchivedRecord | None:
        return self.records.get(self.latest_key) if self.latest_key else None

    async def async_collect(self, meter: OneTouchProtocol, time_zone: tzinfo) -> None:
        """Read one bounded batch, retaining individual records after a disconnect."""
        count = await meter.record_count()
        latest_id = await meter.latest_id() if count else 0
        first = await meter.read_by_index(0) if count else None
        snapshot = Snapshot(count, latest_id, first.key if first else None)

        if self.scan is None and self.completed == snapshot:
            return
        if self.scan is None or self.scan.snapshot != snapshot:
            previous = self.completed
            anchor = (
                previous.head
                if previous is not None
                and previous.latest_id < latest_id
                and previous.count <= count
                else None
            )
            pending = self.scan
            resume = None
            if (
                pending is not None
                and pending.snapshot.head is not None
                and pending.snapshot.latest_id < latest_id
                and pending.snapshot.count <= count
            ):
                if pending.index:
                    resume = Prefix(pending.snapshot.head, pending.index, pending.found_latest)
                else:
                    resume = pending.resume
            self.scan = Scan(snapshot, anchor=anchor, resume=resume)
            self._dirty = True

        scan = self.scan
        for _ in range(_RECORDS_PER_BATCH):
            index = scan.index
            if index >= count:
                break
            indexed = first if index == 0 else await meter.read_by_index(index)
            assert indexed is not None
            key = indexed.key
            if key == scan.anchor:
                # The previous complete snapshot already covered this position
                # and the older records still in the meter's ring buffer.
                scan.index = count
                break
            if (resume := scan.resume) is not None and key == resume.head:
                scan.index = min(count, index + resume.length)
                scan.found_latest |= resume.found_latest
                scan.resume = None
                self._dirty = True
                continue

            item = self.records.get(key)
            if item is None or item.record.flags is None:
                identified = await meter.read_by_id(indexed.record_id)
                record = (
                    MeterRecord(indexed, identified.flags)
                    if identified is not None and identified.reading == indexed
                    else MeterRecord(indexed, None)
                )
                item = ArchivedRecord(
                    record,
                    item.measured_at if item else indexed.local_time.replace(tzinfo=time_zone),
                )
                self.records[key] = item
            elif indexed.index_extra is not None and item.record.reading.index_extra != indexed.index_extra:
                item = ArchivedRecord(MeterRecord(indexed, item.record.flags), item.measured_at)
                self.records[key] = item
            if not scan.found_latest and item.record.usable:
                scan.found_latest = True
                self.latest_key = key
            scan.index = index + 1
            self._dirty = True

        if scan.index == count:
            self._dirty = True
            # A measurement can shift every index. Confirm the snapshot before
            # treating it as a complete resume point.
            if not count or (
                await meter.record_count() == count
                and await meter.latest_id() == latest_id
                and (await meter.read_by_index(0)).key == snapshot.head
            ):
                self.completed = snapshot
                self.scan = None
            else:
                self.scan = None
