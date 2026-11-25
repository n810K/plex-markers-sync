#!/usr/bin/env python3
import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import PurePosixPath

TICKS_PER_MS = 10_000
PLEX_MARKER_TAG_TYPE = 12
SEGMENT_TYPES = {"intro": "Intro", "credits": "Outro"}

MARKER_QUERY = """
    SELECT parts.file, taggings.text, taggings.time_offset, taggings.end_time_offset
    FROM taggings
    JOIN tags ON tags.id = taggings.tag_id AND tags.tag_type = ?
    JOIN media_items ON media_items.metadata_item_id = taggings.metadata_item_id
    JOIN media_parts AS parts ON parts.media_item_id = media_items.id
    WHERE taggings.text IN ('intro', 'credits')
      AND taggings.end_time_offset > taggings.time_offset
"""


def read_plex_markers(db_path):
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(MARKER_QUERY, (PLEX_MARKER_TAG_TYPE,)).fetchall()
    finally:
        connection.close()

    markers = {}
    for path, kind, start_ms, end_ms in rows:
        segment_type = SEGMENT_TYPES[kind]
        current = markers.setdefault(path, {}).get(segment_type)
        if current is None or _is_preferred(segment_type, start_ms, current[0]):
            markers[path][segment_type] = (start_ms, end_ms)
    return markers


def _is_preferred(segment_type, start_ms, current_start_ms):
    if segment_type == "Intro":
        return start_ms < current_start_ms
    return start_ms > current_start_ms


def map_path(path, path_maps):
    for plex_prefix, jellyfin_prefix in path_maps:
        if PurePosixPath(path).is_relative_to(plex_prefix):
            return str(PurePosixPath(jellyfin_prefix) / PurePosixPath(path).relative_to(plex_prefix))
    return path


def parse_path_map(value):
    plex_prefix, separator, jellyfin_prefix = value.partition("=")
    if not separator or not plex_prefix or not jellyfin_prefix:
        raise argparse.ArgumentTypeError("expected PLEX_PREFIX=JELLYFIN_PREFIX")
    return plex_prefix, jellyfin_prefix


def missing_segments(item_id, markers, existing):
    present = {segment["Type"] for segment in existing}
    return [
        {
            "ItemId": item_id,
            "Type": segment_type,
            "StartTicks": start_ms * TICKS_PER_MS,
            "EndTicks": end_ms * TICKS_PER_MS,
        }
        for segment_type, (start_ms, end_ms) in sorted(markers.items())
        if segment_type not in present
    ]


class Jellyfin:
    def __init__(self, url, api_key):
        self.url = url.rstrip("/")
        self.headers = {
            "Authorization": f'MediaBrowser Token="{api_key}"',
            "Content-Type": "application/json",
        }

    def request(self, method, path, body=None, headers=None):
        request = urllib.request.Request(
            self.url + path,
            method=method,
            headers={**self.headers, **(headers or {})},
            data=json.dumps(body).encode() if body is not None else None,
        )
        with urllib.request.urlopen(request) as response:
            payload = response.read()
            return (json.loads(payload) if payload else None), response.headers

    def item_ids_by_path(self):
        items, _ = self.request(
            "GET",
            "/Items?Recursive=true&IncludeItemTypes=Episode,Movie&Fields=Path&CollapseBoxSetItems=false",
        )
        return {item["Path"]: item["Id"] for item in items["Items"] if item.get("Path")}

    def segments(self, item_id):
        segments, headers = self.request("GET", f"/MediaSegmentsApi/{item_id}")
        return segments or [], headers.get("ETag") or "*"

    def replace_segments(self, item_id, segments, etag):
        self.request("PUT", f"/MediaSegmentsApi/{item_id}", segments, {"If-Match": etag})


def sync(plex_markers, jellyfin, path_maps, dry_run):
    item_ids = jellyfin.item_ids_by_path()
    counts = {"updated": 0, "unchanged": 0, "not_found": 0, "failed": 0}

    for plex_path, markers in sorted(plex_markers.items()):
        item_id = item_ids.get(map_path(plex_path, path_maps))
        if item_id is None:
            counts["not_found"] += 1
            continue

        existing, etag = jellyfin.segments(item_id)
        new = missing_segments(item_id, markers, existing)
        if not new:
            counts["unchanged"] += 1
            continue

        name = os.path.basename(plex_path)
        if dry_run:
            print(f"would add {', '.join(s['Type'] for s in new)}: {name}")
            counts["updated"] += 1
            continue

        kept = [
            {key: segment[key] for key in ("Id", "ItemId", "Type", "StartTicks", "EndTicks")}
            for segment in existing
        ]
        try:
            jellyfin.replace_segments(item_id, kept + new, etag)
            counts["updated"] += 1
        except urllib.error.HTTPError as error:
            counts["failed"] += 1
            print(f"failed ({error.code}): {name}", file=sys.stderr)

    return counts


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Copy Plex intro and credits markers into Jellyfin through the Intro Skipper plugin."
    )
    parser.add_argument(
        "--plex-db",
        required=True,
        help="path to com.plexapp.plugins.library.db",
    )
    parser.add_argument(
        "--jellyfin-url",
        default="http://localhost:8096",
        help="Jellyfin server URL (default: %(default)s)",
    )
    parser.add_argument(
        "--api-key-file",
        help="file containing a Jellyfin API key (default: the JELLYFIN_API_KEY environment variable)",
    )
    parser.add_argument(
        "--path-map",
        action="append",
        default=[],
        type=parse_path_map,
        metavar="PLEX_PREFIX=JELLYFIN_PREFIX",
        help="rewrite Plex file paths to Jellyfin paths; can be repeated",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would change without writing anything",
    )
    return parser.parse_args(argv)


def read_api_key(api_key_file):
    if api_key_file:
        with open(api_key_file) as file:
            return file.read().strip()
    return os.environ.get("JELLYFIN_API_KEY", "").strip()


def main(argv=None):
    args = parse_args(argv)
    api_key = read_api_key(args.api_key_file)
    if not api_key:
        sys.exit("No Jellyfin API key: set JELLYFIN_API_KEY or pass --api-key-file.")

    plex_markers = read_plex_markers(args.plex_db)
    counts = sync(plex_markers, Jellyfin(args.jellyfin_url, api_key), args.path_map, args.dry_run)

    action = "would update" if args.dry_run else "updated"
    print(
        f"Plex files with markers: {len(plex_markers)}, {action}: {counts['updated']}, "
        f"already had markers: {counts['unchanged']}, not found in Jellyfin: {counts['not_found']}, "
        f"failed: {counts['failed']}"
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
