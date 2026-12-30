import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import TorrentDatabase


class TorrentDatabaseDurabilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.db = TorrentDatabase(os.path.join(folder.name, "torrent_database.json"))

    def _add(self, digit):
        return self.db.add_torrent({"title": f"Torrent {digit}", "infohash": digit * 40})

    def _zero_file(self, path):
        size = os.path.getsize(path)
        with open(path, "wb") as f:
            f.write(b"\0" * size)

    def _titles(self):
        return [torrent["title"] for torrent in self.db.get_tracked_torrents()]

    def test_zeroed_file_is_recovered_from_backup(self):
        self._add("a")
        self._add("b")
        self._zero_file(self.db.db_path)

        self.assertEqual(self._titles(), ["Torrent a", "Torrent b"])
        self.assertEqual(self._add("c"), 3)
        with open(self.db.db_path, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["torrents"]), 3)

    def test_damaged_file_without_backup_is_kept(self):
        self._add("a")
        os.remove(self.db.backup_path)
        self._zero_file(self.db.db_path)

        self.assertEqual(self._titles(), [])
        self._add("b")
        self.assertEqual(len([name for name in os.listdir(self.folder) if ".damaged-" in name]), 1)

    def test_failed_write_keeps_old_content(self):
        self._add("a")
        with patch("database.os.fsync", side_effect=OSError("disk full")):
            self.assertIsNone(self._add("b"))
        self.assertEqual(self._titles(), ["Torrent a"])


if __name__ == "__main__":
    unittest.main()
