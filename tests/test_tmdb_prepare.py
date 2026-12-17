import io
import os
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

import tmdb_organizer as organizer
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

    def test_auto_series_marker_uses_tv_search(self):
        calls = []

        def found(title, year, media):
            calls.append((title, year, media))
            return "Serie Esempio", "2019"

        result = prepare.classify_torrent(
            "Example.Show.S01E02.1080p.mkv", "auto", found)

        self.assertEqual(result.media, "tv")
        self.assertEqual(result.folder_name, "Serie Esempio")
        self.assertEqual(result.source, "TMDB")
        self.assertEqual(calls, [("Example Show", None, "tv")])

    def test_no_fallback_when_tmdb_finds_nothing(self):
        for route in ("auto", "tv", "movie"):
            with self.subTest(route=route):
                result = prepare.classify_torrent(
                    "Example.Show.S01E02.1080p.mkv", route,
                    specific_search=lambda title, year, media: (None, None))
                self.assertIsNone(result)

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
            specific_search=lambda title, year, media: ("Titolo", "2020"))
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
    def setUp(self):
        # Nessun test deve contattare un qBittorrent reale per i conflitti.
        patcher = mock.patch.object(
            prepare, "qb_torrent_files", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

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
                cleanup_folders=mock.DEFAULT,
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


class NamingTests(unittest.TestCase):
    def test_series_title_drops_year(self):
        cases = {
            "Show.Name.2024.S01.1080p": "Show Name",
            "Show Name (2019) S02E01": "Show Name",
            "Show.Name.2x05.720p": "Show Name",
            "[Grp] Show Name - Season 3": "Show Name",
            "1883.S01E01.1080p": "1883",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(prepare.clean_title(name, True), expected)

    def test_tv_search_uses_year_only_as_preference(self):
        sent = []
        results = [
            {"name": "Show", "first_air_date": "2010-01-01"},
            {"name": "Show", "first_air_date": "2024-02-02"},
        ]

        def fake_get(path, params):
            sent.append(dict(params))
            return {"results": results}

        with mock.patch.object(prepare, "_tmdb_get", side_effect=fake_get):
            self.assertEqual(
                prepare.search_tmdb("Show", "2024", "tv"), ("Show", "2024"))
            # stagione 3 di una serie iniziata nel 2010: trovata lo stesso
            self.assertEqual(
                prepare.search_tmdb("Show", "2023", "tv"), ("Show", "2010"))
            prepare.search_tmdb("Film", "2020", "movie")

        self.assertNotIn("first_air_date_year", sent[0])
        self.assertEqual(sent[2]["year"], "2020")

    def test_existing_folder_with_different_spelling_is_reused(self):
        with tempfile.TemporaryDirectory() as base:
            for name in ("Star Wars - Andor", "Dune (2021)", "Show Name 2024"):
                os.makedirs(os.path.join(base, name))
            self.assertEqual(prepare.find_existing_folder(
                base, "Star Wars: Andor", "tv"), "Star Wars - Andor")
            self.assertEqual(prepare.find_existing_folder(
                base, "Show Name", "tv"), "Show Name 2024")
            self.assertEqual(prepare.find_existing_folder(
                base, "Dune  (2021)", "movie"), "Dune (2021)")
            # film: l'anno distingue i remake
            self.assertIsNone(prepare.find_existing_folder(
                base, "Dune (1984)", "movie"))

    def test_main_reuses_existing_folder(self):
        torrent = {"hash": "abc", "name": "Show.S02E01.mkv",
                   "save_path": "/media"}
        with tempfile.TemporaryDirectory() as serie:
            os.makedirs(os.path.join(serie, "Show Name 2024"))
            with mock.patch.multiple(
                    prepare,
                    TMDB_TOKEN="dummy-read-token",
                    SERIE_DIR=serie,
                    qb_login=mock.DEFAULT,
                    qb_versions=mock.DEFAULT,
                    get_torrent_by_hash=mock.DEFAULT,
                    route_for_path=mock.DEFAULT,
                    qb_pause=mock.DEFAULT,
                    cleanup_folders=mock.DEFAULT,
                    classify_torrent=mock.DEFAULT,
                    relocate_torrent=mock.DEFAULT) as patched, \
                    mock.patch("sys.stdout", new_callable=io.StringIO):
                patched["qb_versions"].return_value = ("v5.2.3", "2.15.0")
                patched["get_torrent_by_hash"].return_value = torrent
                patched["route_for_path"].return_value = "auto"
                patched["classify_torrent"].return_value = (
                    prepare.Classification("tv", "Show Name", "TMDB"))
                patched["relocate_torrent"].return_value = True
                self.assertEqual(prepare.main(["--hash", "abc"]), 0)
            self.assertEqual(
                patched["relocate_torrent"].call_args.args[1],
                os.path.join(serie, "Show Name 2024"))


class SharedBlockTests(unittest.TestCase):
    def test_both_scripts_share_identical_logic(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        def block(name):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                text = f.read()
            start = text.index("# >>> BLOCCO CONDIVISO")
            return text[start:text.index("# <<< FINE BLOCCO CONDIVISO")]

        self.assertEqual(block("tmdb_prepare.py"), block("tmdb_organizer.py"))


class CleanupLibraryTests(unittest.TestCase):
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
        self.torrents = []

    def mkdir(self, base, *parts):
        path = os.path.join(base, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def touch(self, base, *parts):
        path = os.path.join(base, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def age(self, path, seconds=3600):
        """Invecchia path e tutto il suo contenuto."""
        stamp = time.time() - seconds
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                os.utime(os.path.join(root, name), (stamp, stamp),
                         follow_symlinks=False)
        os.utime(path, (stamp, stamp))

    def run_cleanup(self):
        self.age(self.film)
        self.age(self.serie)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            prepare.cleanup_library(self.torrents)
        return out.getvalue()

    def test_removes_old_empty_folder(self):
        path = self.mkdir(self.film, "Movie (2020)")
        self.run_cleanup()
        self.assertFalse(os.path.exists(path))

    def test_keeps_recent_folder(self):
        path = self.mkdir(self.film, "Movie (2020)")  # appena creata
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            prepare.cleanup_library([])
        self.assertTrue(os.path.isdir(path))

    def test_keeps_folder_whose_subfolder_changed_recently(self):
        show = self.mkdir(self.serie, "Show")
        season = self.mkdir(self.serie, "Show", "Season 1")
        self.age(self.serie)
        os.utime(season)
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            prepare.cleanup_library([])
        self.assertTrue(os.path.isdir(show))

    def test_removes_folder_without_video_whatever_it_contains(self):
        # Nova Player e simili lasciano file nascosti con la posizione di visione.
        film = self.mkdir(self.film, "Movie (2020)")
        for name in (".movie.mkv.position", "movie.nfo", "movie.srt",
                     ".DS_Store", "._movie.mkv"):
            self.touch(film, name)
        show = self.mkdir(self.serie, "Show")
        self.touch(show, "Season 1", "ep1.it.srt")
        self.touch(show, "@eaDir", "thumb.jpg")
        out = self.run_cleanup()
        self.assertFalse(os.path.exists(film))
        self.assertFalse(os.path.exists(show))
        self.assertIn("PULIZIA", out)

    def test_keeps_folder_with_video_and_its_player_files(self):
        film = self.mkdir(self.film, "Movie (2020)")
        video = self.touch(film, "movie.mkv")
        position = self.touch(film, ".movie.mkv.position")
        self.run_cleanup()
        self.assertTrue(os.path.isfile(video))
        self.assertTrue(os.path.isfile(position))

    def test_video_in_season_folder_keeps_the_series(self):
        video = self.touch(self.serie, "Show", "Season 1", "ep.mkv")
        self.run_cleanup()
        self.assertTrue(os.path.isfile(video))

    def test_subfolders_of_a_kept_title(self):
        film = self.mkdir(self.film, "Movie (2020)")
        self.touch(film, "movie.mkv")
        hidden_only = self.mkdir(film, "Old Release")
        self.touch(hidden_only, ".movie.mkv.position")
        empty = self.mkdir(film, "Vuota")
        subs = self.touch(film, "Subs", "ita.srt")
        self.run_cleanup()
        self.assertFalse(os.path.exists(hidden_only))
        self.assertFalse(os.path.exists(empty))
        # sottotitoli di un film ancora presente: mai cancellati
        self.assertTrue(os.path.isfile(subs))

    def test_incomplete_video_counts_as_video(self):
        part = self.touch(self.film, "Movie (2020)", "movie.mkv.!qB")
        self.run_cleanup()
        self.assertTrue(os.path.isfile(part))

    def test_folders_used_by_torrents_are_kept(self):
        downloading = self.mkdir(self.film, "Downloading (2021)")
        self.touch(downloading, "Release", "movie.nfo")
        waiting = self.mkdir(self.film, "Waiting (2022)")
        self.torrents = [
            {"save_path": downloading,
             "content_path": os.path.join(downloading, "Release")},
            {"save_path": waiting, "content_path": waiting},
        ]
        self.run_cleanup()
        self.assertTrue(os.path.isfile(
            os.path.join(downloading, "Release", "movie.nfo")))
        self.assertTrue(os.path.isdir(waiting))

    def test_symlinks_are_never_followed_or_removed(self):
        target = tempfile.TemporaryDirectory()
        self.addCleanup(target.cleanup)
        open(os.path.join(target.name, "keep.txt"), "w").close()
        film = self.mkdir(self.film, "Linked (2020)")
        os.symlink(target.name, os.path.join(film, "link"))
        self.run_cleanup()
        self.assertTrue(os.path.isdir(film))
        self.assertTrue(os.path.isfile(os.path.join(target.name, "keep.txt")))

    def test_never_removes_base_directories(self):
        self.run_cleanup()
        self.assertTrue(os.path.isdir(self.film))
        self.assertTrue(os.path.isdir(self.serie))

    def test_cleanup_skipped_when_qbittorrent_list_fails(self):
        path = self.mkdir(self.film, "Movie (2020)")
        self.age(self.film)
        with mock.patch.object(
                prepare, "qb_get_json",
                side_effect=urllib.error.URLError("down")), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            prepare.cleanup_folders()
        self.assertTrue(os.path.isdir(path))
        self.assertIn("Pulizia saltata", out.getvalue())


SCRIPTS = ("tmdb_prepare.py", "tmdb_organizer.py")
MODULES = (prepare, organizer)
# Costanti tecniche, non impostazioni: restano nel codice.
CODE_CONSTANTS = {"INCOMPLETE_SUFFIX", "QB_ERRORS"}
CONFIG_START = "# == CONFIGURAZIONE"
CONFIG_END = "# == FINE CONFIGURAZIONE"


def _script_text(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, name), encoding="utf-8") as f:
        return f.read()


class ConfigurationBlockTests(unittest.TestCase):
    """Tutte le impostazioni stanno in un solo blocco, uguale nei due script."""

    def test_config_blocks_are_identical_in_both_scripts(self):
        blocks = []
        for name in SCRIPTS:
            text = _script_text(name)
            blocks.append(
                text[text.index(CONFIG_START):text.index(CONFIG_END)])
        self.assertEqual(blocks[0], blocks[1])

    def test_config_comes_before_shared_logic(self):
        for name in SCRIPTS:
            with self.subTest(script=name):
                text = _script_text(name)
                self.assertLess(
                    text.index(CONFIG_END),
                    text.index("# >>> BLOCCO CONDIVISO"))

    def test_no_settings_outside_config_block(self):
        import ast
        for name in SCRIPTS:
            with self.subTest(script=name):
                text = _script_text(name)
                first = text[:text.index(CONFIG_START)].count("\n") + 1
                last = text[:text.index(CONFIG_END)].count("\n") + 1
                stray = []
                for node in ast.parse(text).body:
                    if not isinstance(node, ast.Assign):
                        continue
                    for target in node.targets:
                        if (isinstance(target, ast.Name)
                                and target.id.isupper()
                                and not target.id.startswith("_")
                                and target.id not in CODE_CONSTANTS
                                and not first <= node.lineno <= last):
                            stray.append(target.id)
                self.assertEqual(stray, [])

    def test_tmdb_language_comes_from_config(self):
        for module in MODULES:
            with self.subTest(module=module.__name__), \
                    mock.patch.object(module, "TMDB_LANGUAGE", "en-US"), \
                    mock.patch.object(
                        module, "_tmdb_get",
                        return_value={"results": []}) as get:
                module.search_tmdb("Titolo", None, "tv")
            self.assertEqual(get.call_args.args[1]["language"], "en-US")

    def test_multi_search_language_comes_from_config(self):
        with mock.patch.object(prepare, "TMDB_LANGUAGE", "en-US"), \
                mock.patch.object(
                    prepare, "_tmdb_get",
                    return_value={"results": []}) as get:
            prepare.search_tmdb_multi("Titolo", None)
        self.assertEqual(get.call_args.args[1]["language"], "en-US")

    def test_tmdb_retries_and_delay_come_from_config(self):
        for module in MODULES:
            with self.subTest(module=module.__name__), \
                    mock.patch.object(module, "TMDB_RETRIES", 3), \
                    mock.patch.object(module, "TMDB_RETRY_DELAY", 7), \
                    mock.patch.object(
                        module, "_tmdb_get", side_effect=OSError("down")) as get, \
                    mock.patch.object(module.time, "sleep") as sleep, \
                    mock.patch("sys.stdout", new_callable=io.StringIO):
                module.search_tmdb("Titolo", None, "tv")
            self.assertEqual(get.call_count, 3)
            self.assertEqual(
                [c.args[0] for c in sleep.call_args_list], [7, 7])

    def test_tmdb_http_timeout_comes_from_config(self):
        for module in MODULES:
            response = mock.MagicMock()
            response.__enter__.return_value = io.StringIO("{}")
            with self.subTest(module=module.__name__), \
                    mock.patch.object(module, "TMDB_HTTP_TIMEOUT", 31), \
                    mock.patch.object(
                        module.urllib.request, "urlopen",
                        return_value=response) as urlopen:
                module._tmdb_get("/search/tv", {"query": "x"})
            self.assertEqual(urlopen.call_args.kwargs["timeout"], 31)

    def test_qb_http_timeout_comes_from_config(self):
        for module in MODULES:
            response = mock.MagicMock()
            response.__enter__.return_value = io.StringIO("[]")
            opener = mock.MagicMock()
            opener.open.return_value = response
            with self.subTest(module=module.__name__), \
                    mock.patch.object(module, "QB_HTTP_TIMEOUT", 44), \
                    mock.patch.object(module, "_opener", opener):
                module.qb_get_json("/api/v2/torrents/info")
            self.assertEqual(opener.open.call_args.kwargs["timeout"], 44)


class DestinationConflictTests(unittest.TestCase):
    """setLocation sovrascrive: se la destinazione ha gia' i file, non spostare."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dst = os.path.join(tmp.name, "Serie Esempio")
        os.makedirs(self.dst)

    def touch(self, *parts):
        path = os.path.join(self.dst, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb"):
            pass
        return path

    def relocate(self, files, save_path="/old"):
        """Esegue relocate_torrent e ritorna (successo, post, start, output)."""
        listing = [{"name": name} for name in files]
        with mock.patch.object(
                prepare, "wait_torrent_stopped",
                return_value={"save_path": save_path}), \
                mock.patch.object(
                    prepare, "qb_torrent_files",
                    return_value=listing) as files_api, \
                mock.patch.object(prepare, "qb_post") as post, \
                mock.patch.object(prepare, "qb_start") as start, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            success = prepare.relocate_torrent("abc", self.dst, "v5.2.3")
        self.files_api = files_api
        return success, post, start, out.getvalue()

    def test_find_conflicts_lists_existing_final_files(self):
        existing = self.touch("Ep.mkv")
        found = prepare.find_destination_conflicts(
            ["Ep.mkv", "Altro.mkv"], self.dst)
        self.assertEqual(found, [existing])

    def test_find_conflicts_follows_torrent_root_folder(self):
        existing = self.touch("Root", "Sub", "Ep.mkv")
        found = prepare.find_destination_conflicts(
            ["Root/Sub/Ep.mkv", "Root/Nuovo.mkv"], self.dst)
        self.assertEqual(found, [existing])

    def test_find_conflicts_sees_incomplete_leftover(self):
        existing = self.touch("Ep.mkv.!qB")
        found = prepare.find_destination_conflicts(["Ep.mkv"], self.dst)
        self.assertEqual(found, [existing])

    def test_find_conflicts_empty_when_destination_is_free(self):
        self.touch("Altro.mkv")
        self.assertEqual(
            prepare.find_destination_conflicts(["Ep.mkv"], self.dst), [])

    def test_conflict_blocks_move_and_start(self):
        self.touch("Ep.mkv")
        success, post, start, output = self.relocate(["Ep.mkv"])
        self.assertFalse(success)
        post.assert_not_called()
        start.assert_not_called()
        self.assertIn("Ep.mkv", output)

    def test_conflict_inside_root_folder_blocks_move(self):
        self.touch("Root", "Ep.mkv")
        success, post, start, _ = self.relocate(["Root/Ep.mkv"])
        self.assertFalse(success)
        post.assert_not_called()
        start.assert_not_called()

    def test_free_destination_still_relocates(self):
        self.touch("Altro.mkv")
        success, post, start, _ = self.relocate(["Ep.mkv"])
        self.assertTrue(success)
        post.assert_called_once_with(
            "/api/v2/torrents/setLocation",
            {"hashes": "abc", "location": self.dst})
        start.assert_called_once_with("abc", "v5.2.3")

    def test_torrent_already_in_destination_skips_check(self):
        self.touch("Ep.mkv")  # sono i file del torrent stesso
        success, post, start, _ = self.relocate(["Ep.mkv"], save_path=self.dst)
        self.assertTrue(success)
        self.files_api.assert_not_called()
        post.assert_not_called()
        start.assert_called_once_with("abc", "v5.2.3")

    def test_unreadable_file_list_warns_and_relocates(self):
        error = urllib.error.HTTPError(
            "http://localhost/api/v2/torrents/files",
            409, "no metadata", {}, io.BytesIO(b""))
        with mock.patch.object(
                prepare, "wait_torrent_stopped",
                return_value={"save_path": "/old"}), \
                mock.patch.object(
                    prepare, "qb_torrent_files", side_effect=error), \
                mock.patch.object(prepare, "qb_post") as post, \
                mock.patch.object(prepare, "qb_start") as start, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            success = prepare.relocate_torrent("abc", self.dst, "v5.2.3")
        self.assertTrue(success)
        post.assert_called_once()
        start.assert_called_once()
        self.assertIn("ATTENZIONE", out.getvalue())


if __name__ == "__main__":
    unittest.main()
