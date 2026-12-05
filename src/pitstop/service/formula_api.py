from datetime import datetime, timezone
from typing import List, Optional

import fastf1
import pandas as pd
import requests
from fastf1.events import EventSchedule

from pitstop.model.race_event import RaceEvent, EventInfo
from pitstop.model.race_session import RaceSession


class FormulaApi:
    JOLPICA_BASE = "https://api.jolpi.ca/ergast/f1"
    REQUEST_TIMEOUT = 10

    SEASON_ROSTER_2026 = {
        "Lando Norris": "Red Bull Racing",
        "Oscar Piastri": "McLaren",
        "Max Verstappen": "Red Bull Racing",
        "Isack Hadjar": "Red Bull Racing",
        "George Russell": "Mercedes",
        "Andrea Kimi Antonelli": "Mercedes",
        "Charles Leclerc": "Ferrari",
        "Lewis Hamilton": "Ferrari",
        "Fernando Alonso": "Aston Martin",
        "Lance Stroll": "Aston Martin",
        "Pierre Gasly": "Alpine",
        "Franco Colapinto": "Alpine",
        "Alexander Albon": "Williams",
        "Carlos Sainz": "Williams",
        "Liam Lawson": "Racing Bulls",
        "Arvid Lindblad": "Racing Bulls",
        "Nico Hülkenberg": "Audi",
        "Gabriel Bortoleto": "Audi",
        "Esteban Ocon": "Haas F1 Team",
        "Oliver Bearman": "Haas F1 Team",
        "Valtteri Bottas": "Cadillac",
        "Sergio Pérez": "Cadillac"
    }

    # Define name mapping (unify duplicates from FastF1 vs roster)
    DRIVER_NAMES = {
        "Andrea Kimi Antonelli": "Kimi Antonelli",
        "Nico Hulkenberg": "Nico Hülkenberg",
        "Sergio Perez": "Sergio Pérez"
    }

    # Define team name mapping (unify duplicates from FastF1 vs roster)
    TEAM_NAMES = {
        "Red Bull": "Red Bull Racing",
        "RB F1 Team": "Racing Bulls",
        "Cadillac F1 Team": "Cadillac",
        "Haas F1 Team": "Haas",
        "Alpine F1 Team": "Alpine"
    }

    cache_directory: Optional[str] = None

    @staticmethod
    def set_cache_directory(cache_dir: str) -> None:
        FormulaApi.cache_directory = cache_dir
        fastf1.Cache.configure(cache_dir=cache_dir)

    @staticmethod
    def get_event_schedule(year: int, include_testing: bool = False) -> EventSchedule:
        return fastf1.get_event_schedule(year, include_testing=include_testing)

    @staticmethod
    def get_next_event(events: List[RaceEvent]) -> Optional[RaceEvent]:
        return next((event for event in events if event.finished is False), None)

    @staticmethod
    def get_all_race_events(schedule: EventSchedule) -> list[RaceEvent]:
        events = []
        now = datetime.now(timezone.utc)

        for _, event in schedule.iterrows():
            sessions = [
                RaceSession(FormulaApi.as_text(event["Session1"]), event["Session1Date"]),
                RaceSession(FormulaApi.as_text(event["Session2"]), event["Session2Date"]),
                RaceSession(FormulaApi.as_text(event["Session3"]), event["Session3Date"]),
                RaceSession(FormulaApi.as_text(event["Session4"]), event["Session4Date"]),
                RaceSession(FormulaApi.as_text(event["Session5"]), event["Session5Date"]),
            ]

            event_info = EventInfo(
                int(event["RoundNumber"]),
                FormulaApi.as_text(event["EventName"]),
                f"{FormulaApi.as_text(event['Location'])} - {FormulaApi.as_text(event['Country'])}",
                event["EventDate"],
                sessions,
            )

            race_event = RaceEvent(event_info)
            race_start = FormulaApi.to_utc(event["Session5Date"])
            if race_start is not None and race_start <= now:
                race_event.finished = True

            events.append(race_event)

        return events

    @staticmethod
    def get_standings(schedule: EventSchedule) -> tuple[list[dict], list[dict]]:
        year = schedule.year
        driver_pts = {}
        constructor_pts = {}

        for driver, team in FormulaApi._get_roster_from_year(year).items():
            driver_pts[FormulaApi.DRIVER_NAMES.get(driver, driver)] = 0
            constructor_pts[FormulaApi.TEAM_NAMES.get(team, team)] = 0

        driver_rows = FormulaApi._standings_rows(
            FormulaApi._get_json(FormulaApi._standings_url(year, "driverStandings")),
            "DriverStandings",
        )
        for row in driver_rows:
            name = FormulaApi._driver_name(row)
            if name is None:
                continue
            driver_pts[name] = FormulaApi._points(row.get("points"))

        constructor_rows = FormulaApi._standings_rows(
            FormulaApi._get_json(FormulaApi._standings_url(year, "constructorStandings")),
            "ConstructorStandings",
        )
        for row in constructor_rows:
            name = FormulaApi._constructor_name(row)
            if name is None:
                continue
            constructor_pts[name] = FormulaApi._points(row.get("points"))

        return FormulaApi._ranked(driver_pts, "Driver"), FormulaApi._ranked(constructor_pts, "Constructor")

    @staticmethod
    def to_utc(value) -> Optional[datetime]:
        if value is None:
            return None
        try:
            if bool(pd.isna(value)):
                return None
        except (TypeError, ValueError):
            return None

        if hasattr(value, "to_pydatetime"):
            value = value.to_pydatetime()
        if not isinstance(value, datetime):
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def as_text(value) -> str:
        if value is None:
            return ""
        try:
            if bool(pd.isna(value)):
                return ""
        except (TypeError, ValueError):
            return str(value)
        return str(value)

    @staticmethod
    def _standings_url(year: int, kind: str) -> str:
        return f"{FormulaApi.JOLPICA_BASE}/{year}/{kind}.json"

    @staticmethod
    def _get_json(url: str) -> dict:
        response = requests.get(
            url,
            timeout=FormulaApi.REQUEST_TIMEOUT,
            headers={"User-Agent": "PitStop/1.0"},
        )
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _standings_rows(payload: dict, key: str) -> list:
        try:
            table = payload["MRData"]["StandingsTable"]
        except (KeyError, TypeError) as exc:
            raise ValueError("Unexpected Jolpica standings payload") from exc

        standings_lists = table.get("StandingsLists") or []
        if not standings_lists:
            return []
        return standings_lists[-1].get(key) or []

    @staticmethod
    def _driver_name(row: dict) -> Optional[str]:
        driver = row.get("Driver") or {}
        given = driver.get("givenName") or ""
        family = driver.get("familyName") or ""
        name = f"{given} {family}".strip()
        if not name:
            return None
        return FormulaApi.DRIVER_NAMES.get(name, name)

    @staticmethod
    def _constructor_name(row: dict) -> Optional[str]:
        constructor = row.get("Constructor") or {}
        name = constructor.get("name") or ""
        if not name:
            return None
        return FormulaApi.TEAM_NAMES.get(name, name)

    @staticmethod
    def _points(value) -> int | float:
        number = float(value or 0)
        if number.is_integer():
            return int(number)
        return number

    @staticmethod
    def _ranked(points: dict, label: str) -> list[dict]:
        ordered = sorted(points.items(), key=lambda item: (-item[1], item[0]))
        return [
            {"Position": index, label: name, "Points": pts}
            for index, (name, pts) in enumerate(ordered, start=1)
        ]

    @staticmethod
    def _get_roster_from_year(year: int) -> dict:
        if year == 2026:
            return FormulaApi.SEASON_ROSTER_2026
        return {}
