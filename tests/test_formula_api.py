from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests

from pitstop.service.formula_api import FormulaApi
from pitstop.model.race_event import RaceEvent, EventInfo


class YearSchedule:
    def __init__(self, year):
        self.year = year


def make_schedule(date):
    data = {
        'RoundNumber': [1],
        'EventName': ['Test GP'],
        'Location': ['Test City'],
        'Country': ['Testland'],
        'EventDate': [date],
        'Session1': ['FP1'],
        'Session1Date': [date],
        'Session2': ['FP2'],
        'Session2Date': [date],
        'Session3': ['FP3'],
        'Session3Date': [date],
        'Session4': ['Q'],
        'Session4Date': [date],
        'Session5': ['R'],
        'Session5Date': [date],
    }

    schedule = pd.DataFrame(data)
    schedule.year = date.year
    return schedule


def make_event(date_offset, finished=False):
    date = datetime.now() + timedelta(days=date_offset)
    info = EventInfo(session=1,
        name="Test GP",
        location="Testland",
        date=date,
        sessions=[])

    event = RaceEvent(info)
    event.finished = finished

    return event


def json_response(payload):
    response = MagicMock()
    response.json.return_value = payload
    return response


def jolpica_drivers(*rows):
    return {
        "MRData": {
            "StandingsTable": {
                "StandingsLists": [{"DriverStandings": list(rows)}]
            }
        }
    }


def jolpica_constructors(*rows):
    return {
        "MRData": {
            "StandingsTable": {
                "StandingsLists": [{"ConstructorStandings": list(rows)}]
            }
        }
    }


def driver_row(given, family, points):
    return {
        "points": str(points),
        "Driver": {"givenName": given, "familyName": family},
    }


def constructor_row(name, points):
    return {
        "points": str(points),
        "Constructor": {"name": name},
    }


def test_get_next_event_returns_next():
    events = [make_event(-2), make_event(0), make_event(5)]
    result = FormulaApi.get_next_event(events)
    assert result is not None
    assert hasattr(result, "date")
    assert result.date.date() == datetime.now().date() + timedelta(days=-2)


def test_get_next_event_returns_next_event_which_is_not_finished():
    events = [make_event(-2, True), make_event(0, True), make_event(5)]
    result = FormulaApi.get_next_event(events)
    assert result is not None
    assert hasattr(result, "date")
    assert result.date.date() == datetime.now().date() + timedelta(days=5)


def test_get_next_event_returns_none_if_all_events_are_finished():
    events = [make_event(-5, True), make_event(-1, True)]
    result = FormulaApi.get_next_event(events)
    assert result is None


def test_get_next_event_same_day_returned():
    events = [make_event(0), make_event(2)]
    result = FormulaApi.get_next_event(events)
    assert result.date.date() == datetime.now().date()


def test_get_all_events_from_year():
    schedule = make_schedule(datetime.now(timezone.utc))
    events = FormulaApi.get_all_race_events(schedule)
    assert len(events) == 1
    assert isinstance(events[0], RaceEvent)


@patch("pitstop.service.formula_api.requests.get")
def test_get_standings(mock_get):
    mock_get.side_effect = [
        json_response(jolpica_drivers(driver_row("Max", "Mustermann", 25))),
        json_response(jolpica_constructors(constructor_row("Test Team", 25))),
    ]

    drivers, constructors = FormulaApi.get_standings(YearSchedule(2024))
    assert drivers[0]["Driver"] == "Max Mustermann"
    assert drivers[0]["Points"] == 25
    assert drivers[0]["Position"] == 1
    assert constructors[0]["Constructor"] == "Test Team"
    assert mock_get.call_args_list[0].args[0].endswith("/2024/driverStandings.json")
    assert mock_get.call_args_list[1].args[0].endswith("/2024/constructorStandings.json")


@patch("pitstop.service.formula_api.requests.get")
def test_get_standings_maps_names_and_seeds_2026_roster(mock_get):
    mock_get.side_effect = [
        json_response(jolpica_drivers(driver_row("Lando", "Norris", 26))),
        json_response(jolpica_constructors(constructor_row("Red Bull", 44))),
    ]

    drivers, constructors = FormulaApi.get_standings(YearSchedule(2026))
    lando = next(row for row in drivers if row["Driver"] == "Lando Norris")
    assert lando["Points"] == 26
    assert lando["Position"] == 1
    assert any(row["Driver"] == "Kimi Antonelli" and row["Points"] == 0 for row in drivers)
    assert all(row["Driver"] != "Andrea Kimi Antonelli" for row in drivers)

    red_bull = next(row for row in constructors if row["Constructor"] == "Red Bull Racing")
    assert red_bull["Points"] == 44
    assert red_bull["Position"] == 1
    assert any(row["Constructor"] == "Haas" for row in constructors)
    assert all(row["Constructor"] != "Haas F1 Team" for row in constructors)


@patch("pitstop.service.formula_api.requests.get")
def test_get_standings_rejects_unexpected_payload(mock_get):
    mock_get.return_value = json_response({})
    with pytest.raises(ValueError):
        FormulaApi.get_standings(YearSchedule(2024))


@patch("pitstop.service.formula_api.requests.get")
def test_get_standings_raises_on_http_error(mock_get):
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("nope")
    mock_get.return_value = response
    with pytest.raises(requests.HTTPError):
        FormulaApi.get_standings(YearSchedule(2024))


@patch('pitstop.service.formula_api.fastf1.get_event_schedule')
def test_get_event_schedule_returns_schedule(mock_get_event_schedule):
    mock_schedule = MagicMock()
    mock_get_event_schedule.return_value = mock_schedule

    result = FormulaApi.get_event_schedule(2025, include_testing=True)
    mock_get_event_schedule.assert_called_once_with(2025, include_testing=True)
    assert result == mock_schedule


@patch('pitstop.service.formula_api.fastf1.Cache')
def test_set_cache_directory_sets_path(mock_cache):
    FormulaApi.set_cache_directory('C:/test/cache')
    mock_cache.configure.assert_called_once_with(cache_dir='C:/test/cache')
    assert FormulaApi.cache_directory == 'C:/test/cache'


def test_event_in_past_is_finished():
    schedule = make_schedule(datetime.now(timezone.utc) - timedelta(days=1))
    events = FormulaApi.get_all_race_events(schedule)
    assert events[0].finished is True


def test_event_race_started_is_finished():
    schedule = make_schedule(datetime.now(timezone.utc) - timedelta(hours=1))
    events = FormulaApi.get_all_race_events(schedule)
    assert events[0].finished is True


def test_event_race_not_started_is_not_finished():
    schedule = make_schedule(datetime.now(timezone.utc) + timedelta(hours=2))
    events = FormulaApi.get_all_race_events(schedule)
    assert events[0].finished is False


def test_event_in_future_not_finished():
    schedule = make_schedule(datetime.now(timezone.utc) + timedelta(days=1))
    events = FormulaApi.get_all_race_events(schedule)
    assert events[0].finished is False


def test_past_event_date_with_future_race_is_not_finished():
    schedule = make_schedule(datetime.now(timezone.utc) + timedelta(hours=3))
    schedule.at[0, "EventDate"] = datetime.now(timezone.utc) - timedelta(days=2)
    events = FormulaApi.get_all_race_events(schedule)
    assert events[0].finished is False


def test_sessions_are_created():
    schedule = make_schedule(datetime.now(timezone.utc))
    events = FormulaApi.get_all_race_events(schedule)
    assert len(events[0].sessions) == 5
