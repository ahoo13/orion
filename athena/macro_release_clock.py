"""Read-only clock rules for historical macro research and verified receipt replay."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Release:
    release_id: str
    embargo: datetime
    source: str
    first_verified_read: datetime | None = None

    def __post_init__(self):
        if not self.release_id or not self.source:
            raise ValueError("release ID and source are required")
        as_utc(self.embargo)
        if self.first_verified_read is not None:
            as_utc(self.first_verified_read)

    def actual_available(self, replay_time: datetime) -> bool:
        now = as_utc(replay_time)
        if self.first_verified_read is None:
            return False
        return now >= max(as_utc(self.embargo), as_utc(self.first_verified_read))


def cluster_releases(releases):
    """Group embargoes by UTC minute; keep each release and original time."""
    by_minute = defaultdict(list)
    ids = set()
    for release in releases:
        if release.release_id in ids:
            raise ValueError("duplicate release ID")
        ids.add(release.release_id)
        minute = as_utc(release.embargo).replace(second=0, microsecond=0)
        by_minute[minute].append(release)
    return {k: tuple(by_minute[k]) for k in sorted(by_minute)}


def close_available(open_time: datetime, replay_time: datetime) -> bool:
    """Nominal time for a 5-minute close, not measured delivery latency."""
    start = as_utc(open_time)
    if start.minute % 5 or start.second or start.microsecond:
        raise ValueError("open time is not on the UTC 5-minute grid")
    return as_utc(replay_time) >= start + timedelta(minutes=5)


DEC10 = datetime(2026, 12, 10, 8, 30, tzinfo=ZoneInfo("America/New_York"))
DEC10_RELEASES = (
    Release("bls-cpi-2026-11", DEC10, "https://www.bls.gov/news.release/archives/cpi_12102026.htm"),
    Release("dol-claims-2026-12-10", DEC10, "https://www.dol.gov/ui/data.pdf?release=20261210"),
    Release("bls-real-earnings-2026-11", DEC10, "https://www.bls.gov/schedule/2026/12_sched_list.htm"),
)
