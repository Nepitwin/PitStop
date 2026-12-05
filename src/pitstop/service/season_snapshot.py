import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from pitstop.model.race_event import EventInfo, RaceEvent
from pitstop.model.race_session import RaceSession
from pitstop.service.formula_api import FormulaApi

YEAR = 2026
SNAPSHOT_NAME = "season_2026.json"
LOCK_NAME = "season_2026.lock"
REFRESH_SECONDS = 300
LIVE_REFRESH_SECONDS = 60
LIVE_WINDOW = timedelta(hours=3)
LOCK_STALE_SECONDS = 120
ZONE = ZoneInfo("Europe/Berlin")

_SNAPSHOT = None
_STARTED = False


def in_live_window(session_starts, now=None) -> bool:
    if now is None:
        now = datetime.now(timezone.utc)
    for raw in session_starts:
        start = _parse_start(raw)
        if start is not None and start <= now < start + LIVE_WINDOW:
            return True
    return False


def context_from_payload(payload: dict) -> dict:
    events = []
    for item in payload.get("events", []):
        sessions = [
            RaceSession(session.get("name", ""), session.get("date", ""))
            for session in item.get("sessions", [])
        ]
        info = EventInfo(
            item.get("session", 0),
            item.get("name", ""),
            item.get("location", ""),
            item.get("date", ""),
            sessions,
        )
        event = RaceEvent(info)
        event.active = bool(item.get("active", False))
        event.finished = bool(item.get("finished", False))
        events.append(event)

    return {
        "events": events,
        "driver_standings": payload.get("driver_standings", []),
        "constructor_standings": payload.get("constructor_standings", []),
    }


def get_snapshot() -> "SeasonSnapshot":
    global _SNAPSHOT  # pylint: disable=global-statement
    cache_dir = Path(FormulaApi.cache_directory or ".")
    if _SNAPSHOT is None or _SNAPSHOT.cache_dir != cache_dir:
        _SNAPSHOT = SeasonSnapshot(cache_dir)
    return _SNAPSHOT


def refresh_now() -> bool:
    return get_snapshot().refresh_locked()


def start_background_refresh() -> None:
    global _STARTED  # pylint: disable=global-statement
    if _STARTED:
        return
    _STARTED = True
    get_snapshot().start()


class SeasonSnapshot:

    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)
        self.path = self.cache_dir / SNAPSHOT_NAME
        self.lock_path = self.cache_dir / LOCK_NAME
        self._memory = None
        self._mtime = None
        self._memory_lock = threading.Lock()

    def load(self) -> dict:
        with self._memory_lock:
            try:
                mtime = self.path.stat().st_mtime
            except OSError:
                return self._memory if self._memory is not None else _empty()

            if self._memory is not None and self._mtime == mtime:
                return self._memory

            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return self._memory if self._memory is not None else _empty()

            self._memory = payload
            self._mtime = mtime
            return payload

    def refresh(self) -> bool:
        try:
            payload = self._build()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            print(f"Season snapshot refresh failed: {exc}")
            return False

        self._write(payload)
        return True

    def refresh_locked(self) -> bool:
        lock_fd = self._acquire_lock()
        if lock_fd is None:
            return False
        try:
            return self.refresh()
        finally:
            self._release_lock(lock_fd)

    def start(self) -> None:
        thread = threading.Thread(target=self._loop, name="season-snapshot", daemon=True)
        thread.start()

    def _loop(self) -> None:
        while True:
            try:
                if not self.path.is_file():
                    self.refresh_locked()
                payload = self.load()
                delay = LIVE_REFRESH_SECONDS if in_live_window(payload.get("session_starts", [])) else REFRESH_SECONDS
                time.sleep(delay)
                self.refresh_locked()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                print(f"Season snapshot refresh loop failed: {exc}")
                time.sleep(LIVE_REFRESH_SECONDS)

    def _build(self) -> dict:
        schedule = FormulaApi.get_event_schedule(YEAR, include_testing=False)
        events = FormulaApi.get_all_race_events(schedule)
        upcoming = FormulaApi.get_next_event(events)
        if upcoming is not None:
            upcoming.active = True

        driver_standings, constructor_standings = FormulaApi.get_standings(schedule)
        serialized, session_starts = _serialize_events(events)
        return {
            "events": serialized,
            "driver_standings": driver_standings,
            "constructor_standings": constructor_standings,
            "session_starts": session_starts,
        }

    def _write(self, payload: dict) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)
        with self._memory_lock:
            self._memory = payload
            self._mtime = self.path.stat().st_mtime
        print(f"Wrote season snapshot to {self.path}")

    def _acquire_lock(self):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._clear_stale_lock()
        try:
            lock_fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except FileExistsError:
            return None
        try:
            os.write(lock_fd, str(os.getpid()).encode())
        except OSError:
            os.close(lock_fd)
            self._unlink_lock()
            return None
        return lock_fd

    def _clear_stale_lock(self) -> None:
        try:
            age = time.time() - self.lock_path.stat().st_mtime
        except OSError:
            return
        if age > LOCK_STALE_SECONDS:
            self._unlink_lock()

    def _release_lock(self, lock_fd: int) -> None:
        os.close(lock_fd)
        self._unlink_lock()

    def _unlink_lock(self) -> None:
        try:
            self.lock_path.unlink()
        except OSError:
            pass


def _empty() -> dict:
    return {
        "events": [],
        "driver_standings": [],
        "constructor_standings": [],
        "session_starts": [],
    }


def _parse_start(raw):
    if not isinstance(raw, str):
        return None
    try:
        start = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return start.astimezone(timezone.utc)


def _serialize_events(events: list[RaceEvent]) -> tuple[list[dict], list[str]]:
    serialized = []
    session_starts = []
    for event in events:
        sessions = []
        for session in event.sessions:
            utc = FormulaApi.to_utc(session.date)
            if utc is None:
                display = ""
            else:
                session_starts.append(utc.isoformat())
                display = str(utc.astimezone(ZONE))
            sessions.append({
                "name": FormulaApi.as_text(session.name),
                "date": display,
            })

        event_utc = FormulaApi.to_utc(event.date)
        serialized.append({
            "session": int(event.session),
            "name": FormulaApi.as_text(event.name),
            "location": FormulaApi.as_text(event.location),
            "date": "" if event_utc is None else str(event_utc.astimezone(ZONE)),
            "active": bool(event.active),
            "finished": bool(event.finished),
            "sessions": sessions,
        })
    return serialized, session_starts
