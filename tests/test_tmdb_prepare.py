import io
import os
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

import tmdb_prepare as prepare


class ClassificationTests(unittest.TestCase):
    def test_series_markers(self):
        names = [
            "Example.Show.S01E02.1080p.mkv",
            "Example.Show.1x02.WEB-DL.mkv",
            "Example.Show.S01.Complete.mkv",
            "Example.Show.Season.2.mkv",
            "Example.Show.Stagione.3.mkv",
            "Example.Show.Complete.Series.mkv",
            "Example.Show.Serie.Completa.mkv",
        ]
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(prepare.has_series_marker(name))

    def test_auto_series_marker_uses_tv_search_and_fallback(self):
        calls = []

        def no_result(title, year, media):
            calls.append((title, year, media))
            return None, None

        result = prepare.classify_torrent(
            "Example.Show.S01E02.1080p.mkv", "auto", no_result)

        self.assertEqual(result.media, "tv")
        self.assertEqual(result.folder_name, "Example Show")
        self.assertEqual(result.source, "FALLBACK")
        self.assertEqual(calls, [("Example Show", None, "tv")])

    def test_auto_movie_from_multi_search(self):
        calls = []

        def movie_result(title, year):
            calls.append((title, year))
            return "movie", "Titolo ufficiale", "2025"

        result = prepare.classify_torrent(
            "Movie.Title.2025.2160p.mkv", "auto",
            multi_search=movie_result)

        self.assertEqual(result.media, "movie")
        self.assertEqual(result.folder_name, "Titolo ufficiale (2025)")
        self.assertEqual(result.source, "TMDB-AUTO")
        self.assertEqual(calls, [("Movie Title", "2025")])

    def test_auto_series_without_marker_from_multi_search(self):
        result = prepare.classify_torrent(
            "Series.Name.1080p.mkv", "auto",
            multi_search=lambda title, year: ("tv", "Nome ufficiale", "2024"))

        self.assertEqual(result.media, "tv")
        self.assertEqual(result.folder_name, "Nome ufficiale")

    def test_auto_unknown_stays_unclassified(self):
        result = prepare.classify_torrent(
            "Unknown.Release.mkv", "auto",
            multi_search=lambda title, year: (None, None, None))
        self.assertIsNone(result)

    def test_manual_path_remains_authoritative(self):
        result = prepare.classify_torrent(
            "Show.S01E02.mkv", "movie",
            specific_search=lambda title, year, media: (None, None))
        self.assertEqual(result.media, "movie")

    def test_multi_result_filters_people_and_prefers_year(self):
        results = [
            {"media_type": "person", "name": "Movie Title"},
            {
                "media_type": "tv", "name": "Movie Title",
                "first_air_date": "2020-01-01",
            },
            {
                "media_type": "movie", "title": "Movie Title",
                "release_date": "2025-05-10",
            },
        ]
        selected = prepare.select_tmdb_multi_result(results, "2025")
        self.assertEqual(selected["media_type"], "movie")


class RoutingTests(unittest.TestCase):
    def test_explicit_auto_and_external_paths(self):
        with mock.patch.multiple(
                prepare,
                INBOX_DIR="/media",
                FILM_DIR="/media/FILM",
                SERIE_DIR="/media/SERIE"):
            self.assertEqual(prepare.route_for_path("/media/FILM"), "movie")
            self.assertEqual(
                prepare.route_for_path("/media/FILM/Existing"), "movie")
            self.assertEqual(prepare.route_for_path("/media/SERIE"), "tv")
            self.assertEqual(prepare.route_for_path("/media"), "auto")
            self.assertEqual(prepare.route_for_path("/media/MUSICA"), "skip")
            self.assertEqual(prepare.route_for_path("/other"), "skip")


class QbittorrentApiTests(unittest.TestCase):
    def test_requests_include_referer_and_form_content_type(self):
        with mock.patch.object(prepare, "QB_URL", "http://localhost:9999"):
            get_request = prepare.build_qb_request("/api/v2/app/version")
            post_request = prepare.build_qb_request(
                "/api/v2/torrents/stop", {"hashes": "abc"})

        self.assertEqual(get_request.get_header("Referer"), "http://localhost:9999")
        self.assertEqual(post_request.get_header("Referer"), "http://localhost:9999")
        self.assertEqual(
            post_request.get_header("Content-type"),
            "application/x-www-form-urlencoded")
        self.assertEqual(get_request.get_method(), "GET")
        self.assertEqual(post_request.get_method(), "POST")

    def test_version_specific_pause_and_start_endpoints(self):
        with mock.patch.object(prepare, "qb_post") as post, \
                mock.patch.object(prepare, "wait_torrent_stopped", return_value={"save_path": "/old"}):
            prepare.qb_pause("abc", "v5.2.3")
            prepare.qb_start("abc", "v5.2.3")
            prepare.qb_pause("abc", "v4.6.7")
            prepare.qb_start("abc", "v4.6.7")

        self.assertEqual(
            [call.args[0] for call in post.call_args_list],
            [
                "/api/v2/torrents/stop",
                "/api/v2/torrents/start",
                "/api/v2/torrents/pause",
                "/api/v2/torrents/resume",
            ])

    def test_torrent_lookup_uses_hash_filter(self):
        calls = []

        def fake_get(path):
            calls.append(path)
            return [{"hash": "abcdef", "name": "Example"}]

        with mock.patch.object(prepare, "qb_get_json", side_effect=fake_get):
            torrent = prepare.get_torrent_by_hash("ABCDEF")

        self.assertEqual(torrent["name"], "Example")
        self.assertEqual(calls, ["/api/v2/torrents/info?hashes=ABCDEF"])

    def test_set_location_errors_never_start_torrent(self):
        for status in (400, 403, 409):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                destination = os.path.join(tmp, "destination")
                error = urllib.error.HTTPError(
                    "http://localhost/api/v2/torrents/setLocation",
                    status, "failure", {}, io.BytesIO(b"failure"))
                with mock.patch.object(
                        prepare, "qb_post", side_effect=error), \
                        mock.patch.object(prepare, "qb_start") as start, \
                        mock.patch.object(prepare, "wait_torrent_stopped", return_value={"save_path": "/old"}):
                    success = prepare.relocate_torrent(
                        "abc", destination, "v5.2.3")
                self.assertFalse(success)
                start.assert_not_called()

    def test_successful_relocation_starts_torrent(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = os.path.join(tmp, "destination")
            with mock.patch.object(prepare, "qb_post") as post, \
                    mock.patch.object(prepare, "qb_start") as start, \
                        mock.patch.object(prepare, "wait_torrent_stopped", return_value={"save_path": "/old"}):
                success = prepare.relocate_torrent(
                    "abc", destination, "v5.2.3")

        self.assertTrue(success)
        post.assert_called_once_with(
            "/api/v2/torrents/setLocation",
            {"hashes": "abc", "location": destination})
        start.assert_called_once_with("abc", "v5.2.3")

    def test_unknown_inbox_torrent_is_paused_and_not_relocated(self):
        torrent = {
            "hash": "abc",
            "name": "Unknown.Release.mkv",
            "save_path": "/media",
        }
        with mock.patch.multiple(
                prepare,
                TMDB_TOKEN="dummy-read-token",
                qb_login=mock.DEFAULT,
                qb_versions=mock.DEFAULT,
                get_torrent_by_hash=mock.DEFAULT,
                route_for_path=mock.DEFAULT,
                qb_pause=mock.DEFAULT,
                cleanup_empty_folders=mock.DEFAULT,
                classify_torrent=mock.DEFAULT,
                relocate_torrent=mock.DEFAULT) as patched:
            patched["qb_versions"].return_value = ("v5.2.3", "2.15.0")
            patched["get_torrent_by_hash"].return_value = torrent
            patched["route_for_path"].return_value = "auto"
            patched["classify_torrent"].return_value = None

            status = prepare.main(["--hash", "abc"])

        self.assertEqual(status, 0)
        patched["qb_pause"].assert_called_once_with("abc", "v5.2.3")
        patched["relocate_torrent"].assert_not_called()


class CleanupEmptyFoldersTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.film = os.path.join(tmp.name, "FILM")
        self.serie = os.path.join(tmp.name, "SERIE")
        os.makedirs(self.film)
        os.makedirs(self.serie)
        patcher = mock.patch.multiple(
            prepare, FILM_DIR=self.film, SERIE_DIR=self.serie,
            CLEANUP_MIN_AGE=60)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mkdir(self, base, *parts, age=3600):
        path = os.path.join(base, *parts)
        os.makedirs(path, exist_ok=True)
        # Creare un figlio aggiorna la mtime dei genitori: li invecchio dopo.
        for depth in range(1, len(parts)):
            old = time.time() - 3600
            os.utime(os.path.join(base, *parts[:depth]), (old, old))
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def run_cleanup(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            prepare.cleanup_empty_folders()

    def test_removes_old_empty_folder(self):
        path = self.mkdir(self.film, "Movie (2020)")
        self.run_cleanup()
        self.assertFalse(os.path.exists(path))

    def test_keeps_recent_empty_folder(self):
        path = self.mkdir(self.film, "Movie (2020)", age=10)
        self.run_cleanup()
        self.assertTrue(os.path.isdir(path))

    def test_removes_nested_empty_folders_in_one_pass(self):
        show = self.mkdir(self.serie, "Show (2020)")
        self.mkdir(self.serie, "Show (2020)", "Season 1")
        self.run_cleanup()
        self.assertFalse(os.path.exists(show))

    def test_removes_folder_with_only_os_metadata_files(self):
        path = self.mkdir(self.film, "Movie (2020)")
        for name in (".DS_Store", "Thumbs.db", "desktop.ini"):
            open(os.path.join(path, name), "w").close()
        stamp = time.time() - 3600
        os.utime(path, (stamp, stamp))
        self.run_cleanup()
        self.assertFalse(os.path.exists(path))

    def test_keeps_folder_with_real_content(self):
        path = self.mkdir(self.serie, "Show (2020)")
        season = self.mkdir(self.serie, "Show (2020)", "Season 1")
        open(os.path.join(season, "ep.mkv"), "w").close()
        self.run_cleanup()
        self.assertTrue(os.path.isfile(os.path.join(season, "ep.mkv")))
        self.assertTrue(os.path.isdir(path))

    def test_keeps_empty_branch_with_recent_child(self):
        show = self.mkdir(self.serie, "Show (2020)")
        self.mkdir(self.serie, "Show (2020)", "Season 1", age=10)
        self.run_cleanup()
        self.assertTrue(os.path.isdir(show))

    def test_never_removes_base_directories(self):
        stamp = time.time() - 3600
        os.utime(self.film, (stamp, stamp))
        os.utime(self.serie, (stamp, stamp))
        self.run_cleanup()
        self.assertTrue(os.path.isdir(self.film))
        self.assertTrue(os.path.isdir(self.serie))


if __name__ == "__main__":
    unittest.main()
