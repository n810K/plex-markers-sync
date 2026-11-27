import io
import unittest
import urllib.error

from plex_markers_to_silo import missing_markers, sync


class FakeSilo:
    def __init__(self, file_ids, stored=None, reject=()):
        self.file_ids = file_ids
        self.stored = stored or {}
        self.reject = set(reject)
        self.writes = {}

    def file_ids_by_path(self):
        return self.file_ids

    def markers(self, file_id):
        return self.stored.get(file_id, {})

    def set_markers(self, file_id, markers):
        if file_id in self.reject:
            raise urllib.error.HTTPError("", 422, "invalid", {}, io.BytesIO())
        self.writes[file_id] = markers


class MissingMarkersTest(unittest.TestCase):
    def test_converts_milliseconds_to_seconds(self):
        self.assertEqual(
            missing_markers({"Intro": (1000, 31500), "Outro": (2_600_000, 2_630_000)}, {}),
            {
                "intro": {"start_seconds": 1.0, "end_seconds": 31.5},
                "credits": {"start_seconds": 2600.0, "end_seconds": 2630.0},
            },
        )

    def test_keeps_existing_segments(self):
        existing = {"intro": {"start_seconds": 0, "end_seconds": 52}, "credits": {}}
        self.assertEqual(
            missing_markers({"Intro": (1000, 2000), "Outro": (5000, 6000)}, existing),
            {"credits": {"start_seconds": 5.0, "end_seconds": 6.0}},
        )


class SyncTest(unittest.TestCase):
    def test_counts_each_outcome(self):
        plex = {
            "/data/tv/a.mkv": {"Intro": (0, 30_000)},
            "/data/tv/b.mkv": {"Intro": (0, 30_000)},
            "/data/tv/c.mkv": {"Outro": (90_000, 99_000)},
            "/data/tv/missing.mkv": {"Intro": (0, 30_000)},
        }
        silo = FakeSilo(
            {"/media/tv/a.mkv": "1", "/media/tv/b.mkv": "2", "/media/tv/c.mkv": "3"},
            stored={"2": {"intro": {"start_seconds": 0, "end_seconds": 29}}},
            reject={"3"},
        )
        counts = sync(plex, silo, [("/data/tv", "/media/tv")], dry_run=False)
        self.assertEqual(counts, {"updated": 1, "unchanged": 1, "not_found": 1, "rejected": 1, "failed": 0})
        self.assertEqual(silo.writes, {"1": {"intro": {"start_seconds": 0.0, "end_seconds": 30.0}}})

    def test_dry_run_writes_nothing(self):
        silo = FakeSilo({"/a.mkv": "1"})
        counts = sync({"/a.mkv": {"Intro": (0, 1000)}}, silo, [], dry_run=True)
        self.assertEqual(counts["updated"], 1)
        self.assertEqual(silo.writes, {})


if __name__ == "__main__":
    unittest.main()
