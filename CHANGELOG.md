# Release notes

Source for GitLab release descriptions. Copy the section for the version you are publishing.

## 0.1.0 — 2026-12-05

The season page no longer rebuilds the year on every visit. `/api/events` renders a saved snapshot, so a warm load is a few tens of milliseconds instead of a full FastF1 walk.

### Changed

- Championship totals come from the Jolpica standings endpoints. FastF1 is used once for the schedule, off the request.
- The snapshot is built before Gunicorn starts, then refreshed in the background: every 5 minutes, and every 60 seconds while a session is inside its three-hour window. A failed refresh keeps the previous snapshot.
- The events fetch starts immediately and no longer waits for the Bootstrap script.
- Runtime and image pins are current: Django 6.1.4, FastF1 3.10.0, Gunicorn 27.0.1, pandas 3.1.2, and `python:3.14.10-alpine3.24`.

### Fixed

- `DEBUG=0` turns debug off. The snapshot and the FastF1 cache stay on the `/var/cache/fastf1` volume across container restarts.
