#!/usr/bin/env python3
"""Copy Plex intro and credits markers into Silo.

Files are matched by path. Only segments Silo does not already have are added, so markers
from TheIntroDB or edited by hand are never overwritten.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plex_markers_to_jellyfin import map_path, parse_path_map, read_plex_markers  # noqa: E402

SILO_KINDS = {"Intro": "intro", "Outro": "credits"}


class Silo:
    def __init__(self, url, api_key):
        self.url = url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "plex-markers-sync",
        }

    def request(self, method, path, body=None, attempts=6):
        for attempt in range(attempts):
            request = urllib.request.Request(
                self.url + path,
                method=method,
                headers=self.headers,
                data=json.dumps(body).encode() if body is not None else None,
            )
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    payload = response.read()
                    return json.loads(payload) if payload else None
            except urllib.error.HTTPError as error:
                # Silo rate-limits API keys; wait as asked and retry.
                if error.code != 429 or attempt == attempts - 1:
                    raise
                time.sleep(min(int(error.headers.get("Retry-After") or 5), 60))

    def use_primary_profile(self):
        profiles = self.request("GET", "/api/v2/profiles")
        if isinstance(profiles, dict):
            profiles = profiles.get("items", profiles.get("profiles", []))
        self.headers["X-Profile-Id"] = str(profiles[0]["id"])

    def file_ids_by_path(self):
        file_ids, cursor = {}, None
        while True:
            query = {"limit": 200, "include_file_paths": "true"}
            if cursor:
                query["cursor"] = cursor
            page = self.request("GET", "/api/v2/admin/catalog/items?" + urllib.parse.urlencode(query))
            for item in page["items"]:
                for version in item.get("versions") or []:
                    if version.get("file_path"):
                        file_ids[version["file_path"]] = version["file_id"]
            if not page["page"].get("has_more"):
                return file_ids
            cursor = page["page"]["next_cursor"]

    def markers(self, file_id):
        return self.request("GET", f"/api/v2/markers/files/{file_id}") or {}

    def set_markers(self, file_id, markers):
        self.request("PUT", f"/api/v2/markers/files/{file_id}", markers)


def missing_markers(markers, existing):
    return {
        SILO_KINDS[kind]: {"start_seconds": start_ms / 1000, "end_seconds": end_ms / 1000}
        for kind, (start_ms, end_ms) in sorted(markers.items())
        if not existing.get(SILO_KINDS[kind])
    }


def sync(plex_markers, silo, path_maps, dry_run):
    file_ids = silo.file_ids_by_path()
    counts = {"updated": 0, "unchanged": 0, "not_found": 0, "rejected": 0, "failed": 0}

    for plex_path, markers in sorted(plex_markers.items()):
        file_id = file_ids.get(map_path(plex_path, path_maps))
        if file_id is None:
            counts["not_found"] += 1
            continue

        name = os.path.basename(plex_path)
        try:
            new = missing_markers(markers, silo.markers(file_id))
            if not new:
                counts["unchanged"] += 1
                continue
            if dry_run:
                print(f"would add {', '.join(new)}: {name}")
            else:
                silo.set_markers(file_id, new)
            counts["updated"] += 1
        except urllib.error.HTTPError as error:
            # Silo refuses markers it judges invalid, such as credits that end past the file's end.
            if error.code == 422:
                counts["rejected"] += 1
                continue
            counts["failed"] += 1
            print(f"failed ({error.code}): {name}", file=sys.stderr)

    return counts


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Copy Plex intro and credits markers into Silo.")
    parser.add_argument("--plex-db", required=True, help="path to com.plexapp.plugins.library.db")
    parser.add_argument(
        "--silo-url", default="http://localhost:8090", help="Silo server URL (default: %(default)s)"
    )
    parser.add_argument(
        "--api-key-file",
        help="file containing a Silo admin API key (default: the SILO_API_KEY environment variable)",
    )
    parser.add_argument(
        "--path-map",
        action="append",
        default=[],
        type=parse_path_map,
        metavar="PLEX_PREFIX=SILO_PREFIX",
        help="rewrite Plex file paths to Silo paths; can be repeated",
    )
    parser.add_argument("--dry-run", action="store_true", help="show what would change without writing anything")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.api_key_file:
        with open(args.api_key_file) as file:
            api_key = file.read().strip()
    else:
        api_key = os.environ.get("SILO_API_KEY", "").strip()
    if not api_key:
        sys.exit("No Silo API key: set SILO_API_KEY or pass --api-key-file.")

    silo = Silo(args.silo_url, api_key)
    silo.use_primary_profile()
    plex_markers = read_plex_markers(args.plex_db)
    counts = sync(plex_markers, silo, args.path_map, args.dry_run)

    action = "would update" if args.dry_run else "updated"
    print(
        f"Plex files with markers: {len(plex_markers)}, {action}: {counts['updated']}, "
        f"already had markers: {counts['unchanged']}, not found in Silo: {counts['not_found']}, "
        f"rejected by Silo: {counts['rejected']}, failed: {counts['failed']}"
    )
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
