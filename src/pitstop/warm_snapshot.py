import os

import django


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pitstop.settings")
    django.setup()
    from pitstop.service.season_snapshot import refresh_now  # pylint: disable=import-outside-toplevel

    try:
        refresh_now()
    except Exception as exc:  # pylint: disable=broad-exception-caught
        print(f"Season snapshot warmup failed: {exc}")


if __name__ == "__main__":
    main()
