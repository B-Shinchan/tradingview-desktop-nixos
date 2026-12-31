#!/usr/bin/env python3
"""Bi-weekly (14-day UTC parity) gate for scheduled GitHub Actions runs."""

from __future__ import annotations

import argparse
import datetime
import os
import sys

DEFAULT_ANCHOR_DATE = "2027-01-04"


def evaluate_schedule(
    *,
    event_name: str,
    force_run: bool,
    anchor_date_str: str,
    now_utc: datetime.datetime | None = None,
) -> tuple[bool, str]:
    anchor_date = datetime.date.fromisoformat(anchor_date_str)
    current_dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    current_date = current_dt.astimezone(datetime.timezone.utc).date()
    days_since_anchor = (current_date - anchor_date).days
    week_diff = days_since_anchor // 7
    parity = week_diff % 2

    if event_name == "workflow_dispatch":
        if force_run:
            return (
                True,
                f"Manual workflow_dispatch with force_run=true on {current_date.isoformat()} UTC "
                f"(anchor={anchor_date.isoformat()}, week_diff={week_diff}, parity={parity}).",
            )
        should_run = days_since_anchor >= 0 and parity == 0
        state = "on-week (running)" if should_run else "off-week (skipping)"
        return (
            should_run,
            f"Manual workflow_dispatch with force_run=false on {current_date.isoformat()} UTC: "
            f"{state} (anchor={anchor_date.isoformat()}, days={days_since_anchor}, week_diff={week_diff}).",
        )

    if days_since_anchor < 0:
        return (
            False,
            f"Scheduled tick {current_date.isoformat()} UTC precedes anchor {anchor_date.isoformat()}; skipping.",
        )

    should_run = parity == 0
    if should_run:
        return (
            True,
            f"Scheduled bi-weekly run active on {current_date.isoformat()} UTC "
            f"(anchor={anchor_date.isoformat()}, days={days_since_anchor}, week_diff={week_diff}).",
        )
    return (
        False,
        f"Scheduled off-week tick on {current_date.isoformat()} UTC — skipping "
        f"(anchor={anchor_date.isoformat()}, days={days_since_anchor}, week_diff={week_diff}).",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bi-weekly UTC parity gate for GitHub Actions.")
    parser.add_argument(
        "--event-name",
        default=os.environ.get("GITHUB_EVENT_NAME", "schedule"),
        help="GitHub event name (e.g., schedule or workflow_dispatch).",
    )
    parser.add_argument(
        "--force-run",
        default=os.environ.get("FORCE_RUN", "true"),
        help="Whether workflow_dispatch overrides the parity check (true/false).",
    )
    parser.add_argument(
        "--anchor-date",
        default=os.environ.get("BIWEEKLY_ANCHOR_DATE", DEFAULT_ANCHOR_DATE),
        help="Fixed Monday anchor date in YYYY-MM-DD (UTC).",
    )
    parser.add_argument(
        "--now-date",
        default=None,
        help="Optional override UTC date (YYYY-MM-DD) for testing.",
    )
    parser.add_argument(
        "--github-output",
        default=os.environ.get("GITHUB_OUTPUT"),
        help="Optional path to GitHub Actions GITHUB_OUTPUT file.",
    )
    parser.add_argument(
        "--step-summary",
        default=os.environ.get("GITHUB_STEP_SUMMARY"),
        help="Optional path to GitHub Actions GITHUB_STEP_SUMMARY file.",
    )
    args = parser.parse_args(argv)

    force_run = str(args.force_run).strip().lower() in {"1", "true", "yes"}
    now_utc = None
    if args.now_date:
        parsed_date = datetime.date.fromisoformat(args.now_date)
        now_utc = datetime.datetime(
            parsed_date.year,
            parsed_date.month,
            parsed_date.day,
            4,
            41,
            tzinfo=datetime.timezone.utc,
        )

    should_run, reason = evaluate_schedule(
        event_name=args.event_name,
        force_run=force_run,
        anchor_date_str=args.anchor_date,
        now_utc=now_utc,
    )
    print(reason)

    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"should_run={'true' if should_run else 'false'}\n")

    if args.step_summary:
        with open(args.step_summary, "a", encoding="utf-8") as f:
            status_label = "RUN" if should_run else "SKIP (off-week)"
            f.write(f"### Bi-Weekly Schedule Gate: {status_label}\n\n{reason}\n\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
