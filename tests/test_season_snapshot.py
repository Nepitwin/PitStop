import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from pitstop.model.race_event import EventInfo, RaceEvent
from pitstop.model.race_session import RaceSession
from pitstop.service.season_snapshot import (
    LOCK_NAME,
    SeasonSnapshot,
    context_from_payload,
    in_live_window,
)

RACE_START = datetime(2099, 6, 1, 13, 0, tzinfo=timezone.utc)


def sample_event():
    info = EventInfo(
        session=1,
        name="Test GP",
        location="Test City - Testland",
        date=RACE_START,
        sessions=[RaceSession("Race", RACE_START)],
    )
    event = RaceEvent(info)
    event.finished = False
    return event


@patch("pitstop.service.season_snapshot.FormulaApi.get_standings")
@patch("pitstop.service.season_snapshot.FormulaApi.get_all_race_events")
@patch("pitstop.service.season_snapshot.FormulaApi.get_event_schedule")
def test_second_read_does_not_call_network(mock_schedule, mock_events, mock_standings, tmp_path):
    mock_schedule.return_value = "schedule"
    mock_events.return_value = [sample_event()]
    mock_standings.return_value = (
        [{"Position": 1, "Driver": "Nico Hülkenberg", "Points": 25.0}],
        [{"Position": 1, "Constructor": "Audi", "Points": 25.0}],
    )

    snapshot = SeasonSnapshot(tmp_path)
    assert snapshot.load()["events"] == []
    mock_schedule.assert_not_called()

    assert snapshot.refresh() is True
    first = snapshot.load()
    second = snapshot.load()
    assert first == second
    assert mock_schedule.call_count == 1
    assert mock_events.call_count == 1
    assert mock_standings.call_count == 1
    mock_schedule.assert_called_once_with(2026, include_testing=False)

    other_worker = SeasonSnapshot(tmp_path)
    reloaded = other_worker.load()
    assert reloaded["driver_standings"][0]["Driver"] == "Nico Hülkenberg"
    assert mock_schedule.call_count == 1

    context = context_from_payload(reloaded)
    assert context["events"][0].active is True
    assert context["events"][0].finished is False
    assert context["events"][0].sessions[0].date_to_string() == "2099-06-01 15:00:00+02:00"
    assert RACE_START.isoformat() in reloaded["session_starts"]


@patch("pitstop.service.season_snapshot.FormulaApi.get_standings")
@patch("pitstop.service.season_snapshot.FormulaApi.get_all_race_events")
@patch("pitstop.service.season_snapshot.FormulaApi.get_event_schedule")
def test_failed_refresh_keeps_previous_snapshot(mock_schedule, mock_events, mock_standings, tmp_path):
    mock_schedule.return_value = "schedule"
    mock_events.return_value = [sample_event()]
    mock_standings.return_value = ([], [])

    snapshot = SeasonSnapshot(tmp_path)
    assert snapshot.refresh() is True

    mock_schedule.side_effect = RuntimeError("down")
    assert snapshot.refresh() is False
    assert snapshot.load()["events"][0]["name"] == "Test GP"
    assert SeasonSnapshot(tmp_path).load()["events"][0]["name"] == "Test GP"
    assert mock_schedule.call_count == 2


@patch("pitstop.service.season_snapshot.FormulaApi.get_event_schedule")
def test_refresh_locked_skips_when_lock_is_held(mock_schedule, tmp_path):
    lock_fd = os.open(tmp_path / LOCK_NAME, os.O_CREAT | os.O_EXCL | os.O_RDWR)
    try:
        snapshot = SeasonSnapshot(tmp_path)
        assert snapshot.refresh_locked() is False
        mock_schedule.assert_not_called()
    finally:
        os.close(lock_fd)


def test_in_live_window():
    now = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)
    started = datetime(2026, 6, 1, 14, 30, tzinfo=timezone.utc)
    ended = now - timedelta(hours=3)
    upcoming = datetime(2026, 6, 1, 16, 0, tzinfo=timezone.utc)

    assert in_live_window([started.isoformat()], now=now) is True
    assert in_live_window([ended.isoformat()], now=now) is False
    assert in_live_window([upcoming.isoformat()], now=now) is False
    assert in_live_window(["not-a-date"], now=now) is False
