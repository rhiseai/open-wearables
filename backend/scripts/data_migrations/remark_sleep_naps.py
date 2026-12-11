#!/usr/bin/env python3
"""Mark naps again in stored sleep history by the 90-minute rule (RHISE-8844).

Since RHISE-7780 every sleep write marks the naps of its source's wake date:
sessions less than 90 minutes apart are one sleep, the chain with the most
sleep is the day's main sleep, the rest are naps. Days written before that
keep their old flags. A WHOOP or Oura day can still count a short sleep
before the night as its main sleep, with its score, and an Apple day never
has a nap.

This script marks every wake date of every sleep source in the window as a
write of that day would (``event_record_service.remark_sleep_naps``), and
rescores the days whose flags change. Sources that flag their own naps keep
them; the rule only adds naps to them. Apple nights already merged under the
old 120-minute gap stay one session: their pieces are gone.

Safe to run again: a day whose flags already follow the rule is not touched
and not rescored. One source per transaction, under the user's sleep writer
lock, so live sleep writes for that user wait for it. ``--pause`` sleeps
between sources to spread the load.

Usage (inside the app container):
    uv run python scripts/data_migrations/remark_sleep_naps.py --dry-run
    uv run python scripts/data_migrations/remark_sleep_naps.py --dry-run --days 365 --verbose
    uv run python scripts/data_migrations/remark_sleep_naps.py --user-id <uuid> --user-id <uuid>
    uv run python scripts/data_migrations/remark_sleep_naps.py --days 180 --pause 0.2
"""

import argparse
import sys
import time
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.services.event_record_service import event_record_service

_SOURCES_QUERY = text("""
    SELECT ds.user_id, ds.id AS data_source_id, ds.provider, count(*) AS sessions
    FROM event_record er
    JOIN data_source ds ON ds.id = er.data_source_id
    WHERE er.category = 'sleep'
      AND er.end_datetime >= :start
      AND (CAST(:user_ids AS uuid[]) IS NULL OR ds.user_id = ANY(CAST(:user_ids AS uuid[])))
    GROUP BY ds.user_id, ds.id, ds.provider
    ORDER BY ds.user_id, ds.id
""")


@dataclass
class Report:
    sources: int = 0
    sessions: int = 0
    to_nap: Counter[str] = field(default_factory=Counter)
    to_main: Counter[str] = field(default_factory=Counter)
    days: Counter[str] = field(default_factory=Counter)
    users: dict[str, set[UUID]] = field(default_factory=dict)
    failed: int = 0

    def print_table(self) -> None:
        print(f"\n{'provider':<14}{'users':>7}{'days':>7}{'-> nap':>8}{'-> main':>9}")
        for provider in sorted(self.days):
            print(
                f"{provider:<14}{len(self.users[provider]):>7}{self.days[provider]:>7}"
                f"{self.to_nap[provider]:>8}{self.to_main[provider]:>9}"
            )
        total_users = len(set().union(*self.users.values())) if self.users else 0
        print(
            f"{'total':<14}{total_users:>7}{sum(self.days.values()):>7}"
            f"{sum(self.to_nap.values()):>8}{sum(self.to_main.values()):>9}"
        )


def remark_all(
    open_session: Callable[[], AbstractContextManager[Session]],
    start: datetime,
    end: datetime,
    *,
    user_ids: list[UUID] | None,
    apply: bool,
    pause: float = 0.0,
    verbose: bool = False,
) -> Report:
    """Mark naps again for every sleep source with a session ending in ``[start, end)``, one transaction each."""
    report = Report()
    with open_session() as db:
        sources = db.execute(
            _SOURCES_QUERY, {"start": start, "user_ids": [str(u) for u in user_ids] if user_ids else None}
        ).fetchall()
        db.rollback()
    report.sources = len(sources)
    report.sessions = sum(s.sessions for s in sources)
    print(f"{report.sources} sleep source(s), {report.sessions} session(s)")

    for index, source in enumerate(sources, 1):
        with open_session() as db:
            try:
                changes = event_record_service.remark_sleep_naps(
                    db, source.user_id, source.data_source_id, start, end, apply=apply
                )
                if apply:
                    db.commit()
                else:
                    db.rollback()
            except Exception as e:  # noqa: BLE001 - one source failing must not stop the rest
                db.rollback()
                report.failed += 1
                print(f"ERROR source {source.data_source_id} ({source.provider}): {e}", file=sys.stderr)
                continue
        if changes:
            provider = source.provider
            report.to_nap[provider] += sum(c.is_nap for c in changes)
            report.to_main[provider] += sum(not c.is_nap for c in changes)
            report.days[provider] += len({c.wake_date for c in changes})
            report.users.setdefault(provider, set()).add(source.user_id)
            if verbose:
                for c in sorted(changes, key=lambda c: c.wake_date):
                    flag = "nap" if c.is_nap else "main"
                    print(f"  {source.user_id} {provider:<12} {c.wake_date} {c.record_id} -> {flag}")
        if index % 100 == 0:
            print(f"  {index}/{len(sources)} sources")
        if pause:
            time.sleep(pause)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Mark naps again in stored sleep history (RHISE-8844).")
    parser.add_argument("--days", type=int, default=180, help="Sessions ending in the last N days (default 180).")
    parser.add_argument("--user-id", type=UUID, action="append", help="Only this user; repeat for more.")
    parser.add_argument("--dry-run", action="store_true", help="Count the changes and undo them.")
    parser.add_argument("--pause", type=float, default=0.1, help="Seconds to sleep between sources (default 0.1).")
    parser.add_argument("--verbose", action="store_true", help="Print every changed session.")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    start = now - timedelta(days=args.days)
    # A session ending today in a zone ahead of UTC still counts.
    end = now + timedelta(days=2)
    print(f"{'DRY RUN' if args.dry_run else 'APPLY'}: sleep sessions ending since {start.date()} ({args.days} days)")

    report = remark_all(
        SessionLocal,
        start,
        end,
        user_ids=args.user_id,
        apply=not args.dry_run,
        pause=args.pause,
        verbose=args.verbose,
    )
    report.print_table()
    if report.failed:
        print(f"{report.failed} source(s) failed, see errors above")
    print("Dry run: nothing changed." if args.dry_run else "Done.")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
