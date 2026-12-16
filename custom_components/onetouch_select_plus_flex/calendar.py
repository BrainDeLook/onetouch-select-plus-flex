"""Expose archived meter records as events on their original measurement dates."""

from datetime import UTC, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .runtime import OneTouchConfigEntry, OneTouchRuntime

_EVENT_DURATION = timedelta(seconds=1)


async def async_setup_entry(
    hass: HomeAssistant, entry: OneTouchConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([OneTouchHistoryCalendar(entry.runtime_data)])


class OneTouchHistoryCalendar(CalendarEntity):
    """A read-only journal of readings rather than a schedule."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "measurement_history"

    def __init__(self, runtime: OneTouchRuntime) -> None:
        self._runtime = runtime
        self._attr_unique_id = f"{runtime.address}_measurement_history"
        self._attr_device_info = runtime.device_info

    @property
    def event(self) -> None:
        """This journal has no scheduled event."""
        return None

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return historical readings in chronological order."""
        events = []
        for item in self._runtime.journal.records.values():
            record = item.record
            start = item.measured_at.astimezone(UTC)
            end = start + _EVENT_DURATION
            if not record.reading.meter_seconds or start >= end_date or end <= start_date:
                continue
            reading = record.reading
            if record.usable:
                summary = f"{reading.mg_dl / 18.0182:.1f} mmol/L"
                description = f"OneTouch #{reading.record_id}\n{reading.mg_dl} mg/dL"
            else:
                summary = f"⚠ OneTouch #{reading.record_id}"
                flags = record.flags.hex() if record.flags is not None else "unknown"
                description = f"Status bytes: {flags}\nRaw value: {reading.mg_dl}"
            if reading.index_extra is not None:
                description += f"\nIndex metadata: {reading.index_extra}\nRaw field 13–14: {reading.battery_raw}"
            events.append(
                CalendarEvent(
                    start=start,
                    end=end,
                    summary=summary,
                    description=description,
                    uid=reading.key,
                )
            )
        return sorted(events, key=lambda event: event.start)
