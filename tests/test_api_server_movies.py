import json
import os
import tempfile
import unittest

import api_server


class MoviePayloadTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.folder = os.path.join(temp_dir.name, "Some.Movie.2014.2160p")
        os.makedirs(self.folder)
        self.link = os.path.join(self.folder, "Some.Movie.2014.2160p.mkv")
        self.target = os.path.join(temp_dir.name, "Torrents", "Some.Movie.2014.2160p-GRP.mkv")

    def _write(self, name, text):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8-sig" if name.endswith(".nfo") else "utf-8") as handle:
            handle.write(text)

    def _payload(self, target=None):
        return api_server._movie_payload(("Some.Movie.2014.2160p", self.link, target or self.target))

    def test_uses_jellyfin_nfo_and_plain_file_name(self):
        self._write("movie.nfo", '<?xml version="1.0" encoding="utf-8"?><movie><title>Some &amp; Movie</title><year>2014</year></movie>')
        payload = self._payload()
        self.assertEqual((payload["title"], payload["year"]), ("Some & Movie", "2014"))
        self.assertEqual(payload["file_name"], "Some.Movie.2014.2160p-GRP.mkv")

    def test_picked_metadata_wins_over_nfo(self):
        self._write("movie.nfo", "<movie><title>Wrong</title></movie>")
        self._write("track.json", json.dumps({"media_metadata": {"title": "Picked", "year": 2015}}))
        payload = self._payload()
        self.assertEqual((payload["title"], payload["year"]), ("Picked", "2015"))

    def test_missing_or_damaged_metadata_leaves_title_empty(self):
        self.assertEqual(self._payload()["title"], "")
        self._write("movie.nfo", "<movie><title>")
        self.assertEqual(self._payload()["title"], "")

    def test_broken_link_shows_link_file_name(self):
        self.assertEqual(self._payload("BROKEN LINK")["file_name"], "Some.Movie.2014.2160p.mkv")


if __name__ == "__main__":
    unittest.main()
