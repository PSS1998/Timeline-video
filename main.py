"""Command line entry point for local Timeline video generation."""

import argparse
import math
from pathlib import Path
import sys

import pytz

from helsinki import load_routes, render_helsinki
from render import render_year
from timeline import load_timeline, shot_lists


def parse_args():
    parser = argparse.ArgumentParser(description="Turn a Google Maps Timeline export into videos.")
    parser.add_argument("--timeline", type=Path, help="Input export. Defaults to timeline.json or Timeline.json.")
    parser.add_argument("--year", type=int, action="append",
                        help="Year to render. Repeat to select multiple years.")
    parser.add_argument("--cut", choices=("both", "detailed", "intercity", "helsinki", "globe"), default="both",
                        help="Annual cuts, a combined Helsinki metro cut, or a country-only globe.")
    parser.add_argument("--duration", type=float, help="Globe video length in seconds. Minimum 5.")
    parser.add_argument("--output", type=Path, default=Path("output"), help="Directory for MP4 files.")
    parser.add_argument("--audio", type=Path, help="Optional local soundtrack file.")
    parser.add_argument("--timezone", default="Europe/Helsinki", help="Time zone for on-screen dates.")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing videos after encoding.")
    return parser.parse_args()


def find_input(explicit):
    if explicit is not None:
        return explicit
    present = [p for p in (Path("timeline.json"), Path("Timeline.json")) if p.is_file()]
    if not present:
        raise ValueError("Put timeline.json next to run.sh or pass --timeline PATH.")
    if len(present) == 2 and not present[0].samefile(present[1]):
        raise ValueError("Found timeline.json and Timeline.json. Choose one with --timeline.")
    return present[0]


def can_render(path, overwrite):
    if path.is_file() and not overwrite:
        print(f"Already exists, skipping {path}. Use --overwrite to replace it.")
        return False
    return True


def main():
    args = parse_args()
    if args.audio is not None and not args.audio.is_file():
        raise ValueError(f"Soundtrack file does not exist: {args.audio}")
    if args.duration is not None and (
            args.cut != "globe" or not math.isfinite(args.duration) or args.duration < 5):
        raise ValueError("--duration requires --cut globe and a finite value of at least 5 seconds.")
    source = find_input(args.timeline)
    if args.cut == "globe":
        from globe import render_globe
        from itinerary import build_itinerary

        output = args.output / "country-travels-globe.mp4"
        if can_render(output,args.overwrite):
            render_globe(build_itinerary(source,args.year or ()),output,args.audio,args.duration)
        return

    try:
        timezone = pytz.timezone(args.timezone)
    except pytz.UnknownTimeZoneError as error:
        raise ValueError(f"Unknown time zone: {args.timezone}") from error
    data = load_timeline(source)
    if not data:
        raise ValueError("No supported movement routes found in this export.")
    years = sorted(set(args.year)) if args.year else (
        sorted(data) if args.cut == "helsinki" else [max(data)]
    )
    for year in years:
        if year not in data:
            raise ValueError(f"No usable movement records in {year}. Available years: {', '.join(map(str,sorted(data)))}.")

    if args.cut == "helsinki":
        routes = load_routes({year:data[year] for year in years})
        if not routes:
            raise ValueError("No Helsinki metro routes found for the selected years.")
        first, last = min(routes), max(routes)
        period = str(first) if first == last else f"{first}-{last}"
        output = args.output / f"{period}-helsinki-movements.mp4"
        if can_render(output, args.overwrite):
            render_helsinki(routes, output, timezone, args.audio)
        return

    available = False
    for year in years:
        intercity, detailed = shot_lists(data[year])
        for detail, cut, shots in [(True, "detailed", detailed), (False, "intercity", intercity)]:
            if args.cut not in ("both", cut):
                continue
            if not shots:
                print(f"No {cut} routes for {year}, skipping.")
                continue
            available = True
            output = args.output / f"{year}-timeline-{cut}-steady.mp4"
            if can_render(output, args.overwrite):
                render_year(year, data[year], shots, detail, output, timezone, args.audio)
    if not available:
        raise ValueError("No routes matched the selected cut and years.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"Error: {error}")
