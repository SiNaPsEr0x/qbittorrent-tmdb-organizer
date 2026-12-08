import io
import os
import shutil
import tempfile
import unittest
import urllib.parse
from unittest import mock

import tmdb_organizer as organizer


class FakeQbittorrent:
    """Simula qBittorrent: rinomina/sposta davvero i file su disco.

    Come nel caso peggiore reale, dopo lo spostamento lascia le cartelle
    d'origine (vuote) dove si trovavano.
    """

    def __init__(self):
        self.torrents = {}
        self.posts = []

    def add(self, hash_, save_path, files, torrent_name=None):
        for name in files:
            full = os.path.join(save_path, *name.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()
        self.torrents[hash_] = {
            "hash": hash_, "name": torrent_name or hash_, "save_path": save_path,
            "files": list(files), "state": "stalledUP"}

    def info(self, hash_):
        t = self.torrents[hash_]
        root = organizer.common_root(t["files"])
        content = os.path.join(t["save_path"], root or t["files"][0])
        return {"hash": hash_, "name": t["name"], "save_path": t["save_path"],
                "content_path": content, "state": t["state"]}

    def get_json(self, path):
        url = urllib.parse.urlparse(path)
        query = urllib.parse.parse_qs(url.query)
        if url.path.endswith("/torrents/files"):
            return [{"name": n} for n in self.torrents[query["hash"][0]]["files"]]
        if url.path.endswith("/torrents/info"):
            hashes = query.get("hashes", [None])[0]
            return [self.info(h) for h in self.torrents
                    if hashes in (None, h)]
        raise AssertionError(path)

    def post(self, path, data):
        self.posts.append((path, data))
        if path.endswith("/renameFolder"):
            t = self.torrents[data["hash"]]
            old, new = data["oldPath"], data["newPath"]
            os.makedirs(os.path.join(t["save_path"], new), exist_ok=True)
            for i, name in enumerate(t["files"]):
                if name.startswith(old + "/"):
                    renamed = new + name[len(old):]
                    src = os.path.join(t["save_path"], *name.split("/"))
                    dst = os.path.join(t["save_path"], *renamed.split("/"))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.move(src, dst)
                    t["files"][i] = renamed
        elif path.endswith("/setLocation"):
            t = self.torrents[data["hashes"]]
            for name in t["files"]:
                src = os.path.join(t["save_path"], *name.split("/"))
                dst = os.path.join(data["location"], *name.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
            t["save_path"] = data["location"]
        else:
            raise AssertionError(path)
        return ""


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.film = os.path.join(tmp.name, "FILM")
        self.serie = os.path.join(tmp.name, "SERIE")
        os.makedirs(self.film)
        os.makedirs(self.serie)
        self.qb = FakeQbittorrent()
        self.tmdb = ("Titolo", "2020")
        patcher = mock.patch.multiple(
            organizer, FILM_DIR=self.film, SERIE_DIR=self.serie,
            qb_get_json=self.qb.get_json, qb_post=self.qb.post,
            search_tmdb=lambda *a, **k: self.tmdb)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = mock.patch.object(organizer.time, "sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def run_all(self, dry_run=False):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            torrents = [self.qb.info(h) for h in list(self.qb.torrents)]
            moved = sum(organizer.process_torrent(t, dry_run) for t in torrents)
        return moved, out.getvalue()

    def exists(self, *parts):
        return os.path.exists(os.path.join(*parts))

    def test_single_file_in_base_dir_moves_into_titled_folder(self):
        self.qb.add("h1", self.film, ["Titolo.2020.1080p.mkv"])
        self.assertEqual(self.run_all()[0], 1)
        self.assertTrue(self.exists(
            self.film, "Titolo (2020)", "Titolo.2020.1080p.mkv"))
        self.assertEqual(self.qb.torrents["h1"]["save_path"],
                         os.path.join(self.film, "Titolo (2020)"))
        self.assertTrue(os.path.isdir(self.film))

    def test_nested_season_folders_are_moved_not_skipped(self):
        self.tmdb = ("Show", "2021")
        self.qb.add("h2", self.serie, [
            "Show.S01.1080p/Season 1/Show.S01E01.mkv",
            "Show.S01.1080p/Season 1/Show.S01E02.mkv",
            "Show.S01.1080p/Show.nfo"])
        self.assertEqual(self.run_all()[0], 1)
        for rel in ("Season 1/Show.S01E01.mkv", "Season 1/Show.S01E02.mkv",
                    "Show.nfo"):
            self.assertTrue(self.exists(self.serie, "Show", *rel.split("/")))
        self.assertFalse(self.exists(self.serie, "Show.S01.1080p"))

    def test_non_video_files_follow_the_torrent(self):
        self.tmdb = ("Show", "2021")
        self.qb.add("h3", self.serie, [
            "Show.S01/ep.mkv", "Show.S01/ep.srt", "Show.S01/cover.jpg"])
        self.run_all()
        for name in ("ep.mkv", "ep.srt", "cover.jpg"):
            self.assertTrue(self.exists(self.serie, "Show", name))

    def test_old_origin_folder_is_removed_when_emptied(self):
        old = os.path.join(self.film, "Vecchio Nome")
        self.qb.add("h4", old, ["Titolo.2020.mkv"])
        open(os.path.join(old, ".DS_Store"), "w").close()
        self.run_all()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(self.exists(
            self.film, "Titolo (2020)", "Titolo.2020.mkv"))

    def test_origin_with_foreign_files_is_kept(self):
        old = os.path.join(self.film, "Vecchio Nome")
        self.qb.add("h5", old, ["Titolo.2020.mkv"])
        open(os.path.join(old, "altro.mkv"), "w").close()
        self.run_all()
        self.assertTrue(self.exists(old, "altro.mkv"))

    def test_other_empty_folders_are_not_touched(self):
        fresh = os.path.join(self.film, "Appena Creata")
        os.makedirs(fresh)
        self.qb.add("h6", self.film, ["Titolo.2020.mkv"])
        self.run_all()
        self.assertTrue(os.path.isdir(fresh))

    def test_base_dirs_are_never_removed(self):
        self.qb.add("h7", self.film, ["Titolo.2020.mkv"])
        self.run_all()
        self.assertTrue(os.path.isdir(self.film))
        self.assertTrue(os.path.isdir(self.serie))

    def test_cleanup_origin_never_removes_an_empty_base_dir(self):
        dst = os.path.join(self.serie, "Show")
        plan = organizer.Plan(None, None, dst, dst, False)
        organizer.cleanup_origin(self.film, plan)
        self.assertTrue(os.path.isdir(self.film))

    def test_cleanup_origin_ignores_paths_outside_library(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        folder = os.path.join(outside.name, "Altro")
        os.makedirs(folder)
        dst = os.path.join(self.film, "Titolo (2020)")
        organizer.cleanup_origin(
            folder, organizer.Plan(None, None, dst, dst, False))
        self.assertTrue(os.path.isdir(folder))

    def test_already_organized_torrent_is_left_alone(self):
        self.qb.add("h8", os.path.join(self.film, "Titolo (2020)"),
                    ["Titolo.2020.mkv"])
        moved, out = self.run_all()
        self.assertEqual(moved, 0)
        self.assertIn("già OK", out)
        self.assertEqual(self.qb.posts, [])

    def test_conflicting_destination_is_skipped(self):
        self.qb.add("h9", self.film, ["Titolo.2020.mkv"])
        dst = os.path.join(self.film, "Titolo (2020)")
        os.makedirs(dst)
        open(os.path.join(dst, "Titolo.2020.mkv"), "w").close()
        moved, out = self.run_all()
        self.assertEqual(moved, 0)
        self.assertIn("Esiste già", out)
        self.assertEqual(self.qb.posts, [])

    def test_dry_run_changes_nothing(self):
        self.qb.add("h10", self.film, ["Titolo.2020.mkv"])
        moved, _ = self.run_all(dry_run=True)
        self.assertEqual(moved, 1)
        self.assertEqual(self.qb.posts, [])
        self.assertTrue(self.exists(self.film, "Titolo.2020.mkv"))

    def test_torrent_without_video_is_ignored(self):
        self.qb.add("h11", self.film, ["libro.pdf"])
        self.assertEqual(self.run_all()[0], 0)
        self.assertEqual(self.qb.posts, [])


    def test_origin_without_video_is_removed_with_leftovers(self):
        old = os.path.join(self.film, "Vecchio Nome")
        self.qb.add("h12", old, ["Titolo.2020.mkv"])
        for name in ("info.nfo", ".Titolo.2020.mkv.position", "._Titolo.2020.mkv"):
            open(os.path.join(old, name), "w").close()
        self.run_all()
        self.assertFalse(os.path.exists(old))

    def test_not_found_on_tmdb_is_left_alone(self):
        self.tmdb = (None, None)
        self.qb.add("h13", self.film, ["Sconosciuto.2020.mkv"])
        moved, out = self.run_all()
        self.assertEqual(moved, 0)
        self.assertEqual(self.qb.posts, [])
        self.assertIn("non trovato su TMDB", out)
        self.assertTrue(self.exists(self.film, "Sconosciuto.2020.mkv"))

    def test_existing_folder_with_different_spelling_is_reused(self):
        self.tmdb = ("Star Wars: Andor", "2022")
        os.makedirs(os.path.join(self.serie, "Star Wars - Andor 2022"))
        self.qb.add("h14", self.serie, ["Andor.S02/ep.mkv"])
        self.run_all()
        self.assertTrue(self.exists(self.serie, "Star Wars - Andor 2022", "ep.mkv"))
        self.assertEqual(sorted(os.listdir(self.serie)),
                         ["Star Wars - Andor 2022"])

    def test_title_comes_from_torrent_name_like_prepare(self):
        queries = []

        def search(title, year, media):
            queries.append((title, year, media))
            return ("Show", "2019")

        self.qb.add("h15", self.serie, ["Show.Name.2x05.720p.mkv"],
                    torrent_name="Show.Name.2024.S02.720p")
        with mock.patch.object(organizer, "search_tmdb", side_effect=search):
            self.run_all()
        self.assertEqual(queries, [("Show Name", "2024", "tv")])

class HelperTests(unittest.TestCase):
    def test_common_root(self):
        self.assertEqual(organizer.common_root(["A/x.mkv", "A/B/y.mkv"]), "A")
        self.assertIsNone(organizer.common_root(["x.mkv", "y.mkv"]))
        self.assertIsNone(organizer.common_root(["A/x.mkv", "B/y.mkv"]))
        self.assertIsNone(organizer.common_root(["A/x.mkv", "y.mkv"]))
        self.assertIsNone(organizer.common_root([]))


if __name__ == "__main__":
    unittest.main()
