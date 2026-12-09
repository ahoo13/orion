"""DGS10 historical replay lookup; no network, trading signals, or live feed."""
import argparse
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import json
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Vintage:
    observation_date: date
    vintage_date: date
    percent: Decimal

    def __post_init__(self):
        if type(self.observation_date) is not date or type(self.vintage_date) is not date:
            raise ValueError("day-precision dates required")
        if self.vintage_date < self.observation_date or not self.percent.is_finite():
            raise ValueError("invalid DGS10 vintage")

    @property
    def source(self):
        return f"https://alfred.stlouisfed.org/release?rd={self.vintage_date.isoformat()}&rid=18"


def replay_as_of(at, vintages):
    """Exclude the entire vintage day in New York absent verified receipt time."""
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("replay timestamp must include a timezone")
    local_day = at.astimezone(NEW_YORK).date()
    eligible = {}
    for item in vintages:
        if item.vintage_date >= local_day:
            continue
        key = item.observation_date, item.vintage_date
        if key in eligible and eligible[key].percent != item.percent:
            raise ValueError("conflicting values for the same DGS10 vintage")
        eligible[key] = item
    return eligible[max(eligible)] if eligible else None


# Four published H.15 release rows from ALFRED; not a complete history.
SAMPLE = tuple(
    Vintage(date.fromisoformat(obs), date.fromisoformat(vintage), Decimal(value))
    for obs, vintage, value in (
        ("2026-12-01", "2026-12-02", "5.06"),
        ("2026-12-02", "2026-12-03", "5.07"),
        ("2026-12-03", "2026-12-04", "5.08"),
        ("2026-12-04", "2026-12-07", "5.01"),
    )
)


def main():
    parser = argparse.ArgumentParser(description="Replay four archived DGS10 observations")
    parser.add_argument("as_of", help="ISO 8601 timestamp with UTC offset")
    args = parser.parse_args()
    try:
        record = replay_as_of(datetime.fromisoformat(args.as_of), SAMPLE)
    except ValueError as exc:
        parser.error(str(exc))
    result = {
        "series": "DGS10", "status": "fixture_only" if record else "missing_in_fixture",
        "as_of": args.as_of, "vintage_precision": "day",
        "exact_release_time": None, "first_receipt_utc": None, "signal_allowed": False,
    }
    if record:
        result.update(
            observation_date=record.observation_date.isoformat(),
            vintage_date=record.vintage_date.isoformat(),
            percent=str(record.percent), source=record.source,
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
