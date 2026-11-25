import sqlite3
import tempfile
import unittest
from pathlib import Path

from plex_markers_to_jellyfin import map_path, missing_segments, parse_path_map, read_plex_markers, sync

SCHEMA = """
    CREATE TABLE tags (id INTEGER PRIMARY KEY, tag_type INTEGER);
    CREATE TABLE taggings (metadata_item_id INTEGER, tag_id INTEGER, text TEXT,
                           time_offset INTEGER, end_time_offset INTEGER);
    CREATE TABLE media_items (id INTEGER PRIMARY KEY, metadata_item_id INTEGER);
    CREATE TABLE media_parts (media_item_id INTEGER, file TEXT);
"""


def make_plex_db(directory, markers):
    path = Path(directory) / "library.db"
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    connection.execute("INSERT INTO tags VALUES (1, 12)")
    for item_id, (file, kind, start, end) in enumerate(markers, start=1):
        connection.execute("INSERT INTO media_items VALUES (?, ?)", (item_id, item_id))
        connection.execute("INSERT INTO media_parts VALUES (?, ?)", (item_id, file))
        connection.execute("INSERT INTO taggings VALUES (?, 1, ?, ?, ?)", (item_id, kind, start, end))
    connection.commit()
    connection.close()
    return path


class FakeJellyfin:
    def __init__(self, items, segments=None):
        self.items = items
        self.stored = segments or {}
        self.writes = []

    def item_ids_by_path(self):
        return self.items

    def segments(self, item_id):
        return self.stored.get(item_id, []), "*"

    def replace_segments(self, item_id, segments, etag):
        self.writes.append((item_id, segments))


class ReadPlexMarkersTest(unittest.TestCase):
    def test_reads_intro_and_credits_in_milliseconds(self):
        with tempfile.TemporaryDirectory() as directory:
            db = make_plex_db(directory, [
                ("/tv/a.mkv", "intro", 1000, 31000),
                ("/tv/b.mkv", "credits", 2000000, 2100000),
            ])
            self.assertEqual(read_plex_markers(db), {
                "/tv/a.mkv": {"Intro": (1000, 31000)},
                "/tv/b.mkv": {"Outro": (2000000, 2100000)},
            })

    def test_keeps_earliest_intro_and_last_credits(self):
        with tempfile.TemporaryDirectory() as directory:
            db = make_plex_db(directory, [
                ("/tv/a.mkv", "intro", 90000, 120000),
                ("/tv/a.mkv", "intro", 5000, 35000),
                ("/tv/a.mkv", "credits", 1000000, 1100000),
                ("/tv/a.mkv", "credits", 2500000, 2600000),
            ])
            self.assertEqual(read_plex_markers(db)["/tv/a.mkv"], {
                "Intro": (5000, 35000),
                "Outro": (2500000, 2600000),
            })

    def test_ignores_empty_markers(self):
        with tempfile.TemporaryDirectory() as directory:
            db = make_plex_db(directory, [("/tv/a.mkv", "intro", 5000, 5000)])
            self.assertEqual(read_plex_markers(db), {})


class PathMapTest(unittest.TestCase):
    def test_rewrites_matching_prefix(self):
        maps = [parse_path_map("/data/tv=/media/tv")]
        self.assertEqual(map_path("/data/tv/Show/S01E01.mkv", maps), "/media/tv/Show/S01E01.mkv")

    def test_leaves_other_paths_alone(self):
        maps = [parse_path_map("/data/tv=/media/tv")]
        self.assertEqual(map_path("/data/tvshows/S01E01.mkv", maps), "/data/tvshows/S01E01.mkv")

    def test_rejects_malformed_map(self):
        with self.assertRaises(Exception):
            parse_path_map("/data/tv")


class SyncTest(unittest.TestCase):
    def test_adds_only_missing_segment_types(self):
        existing = [{"Id": "s1", "ItemId": "i1", "Type": "Intro", "StartTicks": 1, "EndTicks": 2}]
        new = missing_segments("i1", {"Intro": (0, 30000), "Outro": (100000, 130000)}, existing)
        self.assertEqual(new, [{"ItemId": "i1", "Type": "Outro", "StartTicks": 1_000_000_000, "EndTicks": 1_300_000_000}])

    def test_writes_new_segments_and_keeps_existing(self):
        existing = [{"Id": "s1", "ItemId": "i1", "Type": "Intro", "StartTicks": 1, "EndTicks": 2, "Extra": True}]
        jellyfin = FakeJellyfin({"/tv/a.mkv": "i1"}, {"i1": existing})
        counts = sync({"/tv/a.mkv": {"Outro": (100, 200)}}, jellyfin, [], dry_run=False)
        self.assertEqual(counts["updated"], 1)
        item_id, written = jellyfin.writes[0]
        self.assertEqual(item_id, "i1")
        self.assertEqual([s["Type"] for s in written], ["Intro", "Outro"])
        self.assertNotIn("Extra", written[0])

    def test_dry_run_writes_nothing(self):
        jellyfin = FakeJellyfin({"/tv/a.mkv": "i1"})
        counts = sync({"/tv/a.mkv": {"Intro": (0, 1000)}}, jellyfin, [], dry_run=True)
        self.assertEqual(counts["updated"], 1)
        self.assertEqual(jellyfin.writes, [])

    def test_counts_unmatched_and_unchanged(self):
        existing = [{"Id": "s1", "ItemId": "i1", "Type": "Intro", "StartTicks": 0, "EndTicks": 1}]
        jellyfin = FakeJellyfin({"/tv/a.mkv": "i1"}, {"i1": existing})
        counts = sync({"/tv/a.mkv": {"Intro": (0, 1000)}, "/tv/missing.mkv": {"Intro": (0, 1000)}},
                      jellyfin, [], dry_run=False)
        self.assertEqual(counts, {"updated": 0, "unchanged": 1, "not_found": 1, "failed": 0})


if __name__ == "__main__":
    unittest.main()
