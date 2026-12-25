"""Tests for tmdbtag — standard library only, no pytest needed.

    python3 -m unittest discover -s tests -v
"""

import http.client
import importlib.machinery
import importlib.util
import io
import json
import shutil
import struct
import subprocess
import sys
import os
import tempfile
import time
import unittest
import urllib.error
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("tmdbtag", str(ROOT / "tmdbtag.py"))
_spec = importlib.util.spec_from_loader("tmdbtag", _loader)
t = importlib.util.module_from_spec(_spec)
sys.modules["tmdbtag"] = t
_loader.exec_module(t)


# --------------------------------------------------------------------------- #

class TestParseRelease(unittest.TestCase):
    CASES = [
        ("Der.Turm.der.Raben.Die.Gefaehrten.German.2001.EXTENDED.1080p.BluRay.x264-GRP",
         "Der Turm der Raben Die Gefaehrten", 2001),
        ("Star.Courier.2077.2017.2160p.UHD.BluRay.x265.10bit.HDR.DTS-HD.MA.TrueHD.7.1-GRP",
         "Star Courier 2077", 2017),
        ("1934.2019.German.DL.1080p.BluRay.x264-GRP", "1934", 2019),
        ("2005.2009.1080p.BluRay.x264-GRP", "2005", 2009),
        ("Ant-Lord.Far.From.Shore.2019.MULTi.COMPLETE.UHD.BLURAY-GRP",
         "Ant-Lord Far From Shore", 2019),
        ("Undertow (2010)", "Undertow", 2010),
        ("Tidepool.2019.KOREAN.1080p.BluRay.H264.AAC-GRP", "Tidepool", 2019),
        ("The.Glass.Harbor.1999.REMASTERED.1080p.BluRay.x265-GRP", "The Glass Harbor", 1999),
        ("Sand.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265-GRP",
         "Sand Part Two", 2024),
        ("Der.Leuchtturm.1981.Directors.Cut.German.DTS.1080p.BluRay.x264-GRP", "Der Leuchtturm", 1981),
        ("Reactor.2.Final.Hour.1991.1080p.BluRay.x264", "Reactor 2 Final Hour", 1991),
        ("Wolfsbane_1922_720p_BluRay", "Wolfsbane", 1922),
        ("Renee [2001] 1080p", "Renee", 2001),
        # "Web" is a title word here, not the source: the title used to be
        # cut off at "Iron" and the wrong film got tagged.
        ("Iron.Web.A.Night.in.Kyoto.2023.German.DL.EAC3.1080p.WEB.H265-GRP",
         "Iron Web A Night in Kyoto", 2023),
        ("Open.Fields.2003.German.DL.1080p.BluRay.x264-GRP", "Open Fields", 2003),
        ("Cam.2015.German.DL.1080p.NF.WEB.x264-GRP", "Cam", 2015),
    ]

    def test_cases(self):
        for name, title, year in self.CASES:
            with self.subTest(name=name):
                self.assertEqual(t.parse_release(name), (title, year))

    def test_soft_token_still_stops_without_a_year(self):
        """Without a year the reliable boundary is missing — then 'WEB' has to apply."""
        self.assertEqual(t.parse_release("Some.Film.WEB.H265-GRP"),
                         ("Some Film", None))

    def test_hard_token_still_stops_before_the_year(self):
        """'German' stays hard: otherwise the title would be 'Der Film German'."""
        self.assertEqual(t.parse_release("Der.Film.German.2019.1080p.BluRay-GRP"),
                         ("Der Film", 2019))
        self.assertEqual(t.parse_release("Some.Film.1080p.2019.BluRay-GRP"),
                         ("Some Film", 2019))

    def test_no_year_falls_back_to_stop_token(self):
        self.assertEqual(t.parse_release("Some.Obscure.Film.1080p.WEB-DL-GRP"),
                         ("Some Obscure Film", None))

    def test_year_at_index_zero_stays_in_title(self):
        # "1934" without a year must not be taken for the year
        title, year = t.parse_release("1934.1080p.BluRay.x264")
        self.assertEqual(title, "1934")
        self.assertIsNone(year)

    def test_implausible_future_year_ignored(self):
        title, year = t.parse_release("Star.Courier.2077.1080p.BluRay")
        self.assertEqual(title, "Star Courier 2077")
        self.assertIsNone(year)

    def test_existing_tag_is_stripped(self):
        self.assertEqual(t.parse_release("The.Glass.Harbor.1999 [tmdbid-603].1080p"),
                         ("The Glass Harbor", 1999))


class TestSourceName(unittest.TestCase):
    """Releases often come as a folder with the scene name and an abbreviated
    file inside — then the folder has to be the search source."""

    REL = "Some.Film.2019.German.DL.1080p.BluRay.x264-GRP"

    def src(self, rel):
        return t.source_name(Path("/lib") / rel)

    def test_obfuscated_file_in_release_folder_uses_folder(self):
        self.assertEqual(self.src(f"{self.REL}/grp-somefilm-1080p.mkv"), self.REL)

    def test_generic_file_uses_folder(self):
        self.assertEqual(self.src(f"{self.REL}/movie.mkv"), self.REL)

    def test_full_scene_filename_wins_over_folder(self):
        f = "Other.Movie.2005.1080p.BluRay.x264-XYZ"
        self.assertEqual(self.src(f"{self.REL}/{f}.mkv"), f)

    def test_collection_folder_is_not_a_release(self):
        # No year in the folder: the file name stays the source, even without a year
        self.assertEqual(self.src("Western Collection/Dusty.Trails.mkv"), "Dusty.Trails")

    def test_folder_with_year_but_no_release_tokens_is_ignored(self):
        self.assertEqual(self.src("Movies 2024/Dusty.Trails.mkv"), "Dusty.Trails")


class TestScoring(unittest.TestCase):
    def test_norm_ignores_articles_and_diacritics(self):
        self.assertEqual(t.norm("Der Hut des Schamanen"), t.norm("Hut des Schamanen"))
        self.assertEqual(t.norm("Renée"), t.norm("Renee"))
        self.assertEqual(t.norm("Grüße"), t.norm("Gruesse".replace("ue", "ü")))

    def test_matching_year_beats_wrong_year(self):
        good = {"id": 1, "title": "Der Leuchtturm", "release_date": "1981-09-17"}
        bad = {"id": 2, "title": "Der Leuchtturm", "release_date": "1997-01-01"}
        self.assertGreater(t.score(good, "Der Leuchtturm", 1981), t.score(bad, "Der Leuchtturm", 1981))

    def test_title_similarity_matters(self):
        near = {"id": 1, "title": "The Glass Harbor", "release_date": "1999-03-30"}
        far = {"id": 2, "title": "Glass Harbor Returns", "release_date": "1999-03-30"}
        self.assertGreater(t.score(near, "The Glass Harbor", 1999), t.score(far, "The Glass Harbor", 1999))


class TestUmlauts(unittest.TestCase):
    """Scene releases spell umlauts out as ae/oe/ue."""

    PAIRS = [
        ("Die Faehre", "Die Fähre"),
        ("Mach ju Hoefe", "Mach ju Höfe"),
        ("Maenner die auf Wolken warten", "Männer, die auf Wolken warten"),
        ("Ueber uns der Mond", "Über uns der Mond"),
        ("Toedliche Ostern", "Tödliche Ostern"),
        ("Das weisse Tuch", "Das weiße Tuch"),
    ]

    def test_folded_titles_match(self):
        for scene, real in self.PAIRS:
            with self.subTest(scene=scene):
                self.assertGreaterEqual(t.similarity(scene, real), 0.95)

    def test_folding_does_not_break_normal_titles(self):
        # 'ue' in 'Queen' gets folded too — that must not ruin the comparison,
        # because similarity() also checks the unfolded variant.
        self.assertEqual(t.similarity("Queen", "Queen"), 1.0)
        self.assertLess(t.similarity("Queen", "Quentin Talbot"), 0.7)

    def test_unfold_generates_umlaut_query(self):
        self.assertEqual(t.unfold_umlauts("Die Faehre"), "Die Fähre")
        self.assertEqual(t.unfold_umlauts("Ueber uns"), "Über uns")

    def test_search_retries_with_umlaut_spelling(self):
        """Regression: the umlaut fallback has to reach the search."""
        seen = []

        class FakeTmdb:
            lang = "de-DE"

            def search(self, q, y, lang=None):
                seen.append(q)
                # Only the real umlaut spelling yields a hit
                if "Fähre" in q:
                    return [{"id": 22954, "title": "Die Fähre",
                             "original_title": "Die Fähre",
                             "release_date": "2009-10-22", "popularity": 10}]
                return []

        got = t.find_candidates(FakeTmdb(), "Die Faehre", 2009)
        self.assertTrue(any("Fähre" in q for q in seen),
                        f"umlaut variant never searched, only: {seen}")
        self.assertEqual([r["id"] for r in got], [22954])

    def test_search_stops_early_on_strong_hit(self):
        """No needless second request when the first one hits."""
        calls = []

        class FakeTmdb:
            lang = "de-DE"

            def search(self, q, y, lang=None):
                calls.append(q)
                return [{"id": 603, "title": "Der Leuchtturm", "original_title": "Der Leuchtturm",
                         "release_date": "1981-09-17", "popularity": 30}]

        t.find_candidates(FakeTmdb(), "Der Leuchtturm", 1981)
        self.assertEqual(len(calls), 1, f"too many requests: {calls}")


class TestNaming(unittest.TestCase):
    MOVIE = {"id": 387, "title": "Der Leuchtturm", "original_title": "Der Leuchtturm",
             "release_date": "1981-09-17"}

    def test_suffix_keeps_original_name(self):
        stem = "Der.Leuchtturm.1981.German.DL.1080p.BluRay.x264-GRP"
        out = t.new_stem(stem, t.build_tag(387))
        self.assertEqual(out, f"{stem} [tmdbid-387]")

    def test_sanitize_strips_path_separators(self):
        self.assertEqual(t.sanitize("A/B: C?"), "A-B - C")

    def test_tag_regex_detects_existing(self):
        self.assertTrue(t.TAG_RE.search("Film [tmdbid-1].mkv"))
        self.assertFalse(t.TAG_RE.search("Film [1080p].mkv"))


# --------------------------------------------------------------------------- #
# End to end against a fake TMDB API
# --------------------------------------------------------------------------- #

DB = {
    "der leuchtturm": {"id": 387, "title": "Der Leuchtturm", "original_title": "Der Leuchtturm",
                 "release_date": "1981-09-17", "popularity": 30,
                 "overview": "A keeper alone.", "imdb_id": "tt1234567"},
    "glass harbor": {"id": 603, "title": "Glass Harbor", "original_title": "The Glass Harbor",
               "release_date": "1999-03-30", "popularity": 80,
               "overview": "A pilot in the fog."},
    "some film": {"id": 4242, "title": "Some Film", "original_title": "Some Film",
                  "release_date": "2019-05-01", "popularity": 5,
                  "overview": "Invented film for tests."},
}


def fake_get(self, path, **p):
    if path == "/search/movie":
        q = t.norm(p.get("query", ""))
        return {"results": [v for k, v in DB.items() if k in q or q in k]}
    if path.startswith("/movie/"):
        i = int(path.rsplit("/", 1)[-1])
        return next((v for v in DB.values() if v["id"] == i), {})
    return {}


class E2EBase(unittest.TestCase):
    def setUp(self):
        # Save every piece of module state we touch — otherwise a test's result
        # depends on which test ran before it.
        self._saved = {n: getattr(t, n)
                       for n in ("load_key", "LOG_FILE", "CONFIG_DIR", "CONFIG_FILE")}
        self._real_get = t.Tmdb._get
        t.Tmdb._get = fake_get
        t.load_key = lambda: "fake"
        self.tmp = Path(tempfile.mkdtemp())
        t.LOG_FILE = self.tmp / "renames.jsonl"
        t.CONFIG_DIR = self.tmp
        t.CONFIG_FILE = self.tmp / "config.json"

    def tearDown(self):
        t.Tmdb._get = self._real_get
        for n, v in self._saved.items():
            setattr(t, n, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, rel, size=60 * 1024 * 1024):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"0" * size)
        return p

    def run_cli(self, *argv):
        sys.argv = ["tmdbtag", *argv]
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = t.main()
        return rc, buf.getvalue()

    def run_small(self, workers=6):
        """Run with tiny test files: minimum size off, parallelism set."""
        with mock.patch.object(t, "WORKERS", workers), mock.patch.object(t, "MIN_SIZE", 0):
            return self.run_cli(str(self.tmp))

    def names(self):
        return sorted(str(p.relative_to(self.tmp))
                      for p in self.tmp.rglob("*") if p.name != "renames.jsonl")


class TestEndToEnd(E2EBase):
    def test_renames_video_and_sidecars(self):
        d = "Der.Leuchtturm.1981.German.DL.1080p.BluRay.x264-GRP"
        self.make(f"{d}/{d}.mkv")
        self.make(f"{d}/{d}.ger.forced.srt", 10)
        self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn(f"{d}/{d} [tmdbid-387].mkv", got)
        self.assertIn(f"{d}/{d} [tmdbid-387].ger.forced.srt", got)

    def test_dry_run_changes_nothing(self):
        d = "Der.Leuchtturm.1981.German.DL.1080p.BluRay.x264-GRP"
        self.make(f"{d}/{d}.mkv")
        before = self.names()
        self.run_cli("-n", str(self.tmp))
        self.assertEqual(before, self.names())

    def test_obfuscated_file_matched_via_release_folder(self):
        d = "Some.Film.2019.German.DL.1080p.BluRay.x264-GRP"
        self.make(f"{d}/grp-sf-1080p.mkv")
        self.run_cli(str(self.tmp))
        self.assertIn(f"{d}/grp-sf-1080p [tmdbid-4242].mkv", self.names())

    def test_already_tagged_is_skipped(self):
        p = self.make("flat/The.Glass.Harbor.1999 [tmdbid-603].mkv")
        self.run_cli(str(self.tmp))
        self.assertTrue(p.exists())

    def test_sample_and_small_files_ignored(self):
        self.make("flat/sample.mkv", 1024)
        self.make("flat/The.Glass.Harbor.1999.1080p-GRP.mkv", 1024)  # below the minimum size
        with self.assertRaises(SystemExit) as cm:
            self.run_cli(str(self.tmp))
        self.assertIn("No video files found", str(cm.exception))

    def test_sample_ignored_but_real_file_processed(self):
        self.make("flat/Der.Leuchtturm.1981.German.1080p-GRP-sample.mkv")
        self.make("flat/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn("flat/Der.Leuchtturm.1981.German.1080p-GRP-sample.mkv", got)
        self.assertIn("flat/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv", got)

    def test_log_written_incrementally(self):
        """After an abort in the middle of a run, undo still has to work."""
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-AAA.mkv")
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-BBB.mkv")
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-CCC.mkv")

        calls = {"n": 0}
        real = t.Tmdb._get

        def die_on_third(self, path, **p):
            calls["n"] += 1
            if calls["n"] > 2:
                raise KeyboardInterrupt
            return real(self, path, **p)

        t.Tmdb._get = die_on_third
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.run_cli(str(self.tmp))
        finally:
            t.Tmdb._get = real

        self.assertTrue(t.LOG_FILE.exists(), "log missing after abort")
        rows = [json.loads(l) for l in t.LOG_FILE.read_text().splitlines() if l.strip()]
        self.assertGreater(len(rows), 0, "no rename logged — undo impossible")

    def test_undo_restores_names(self):
        d = "Der.Leuchtturm.1981.German.DL.1080p.BluRay.x264-GRP"
        self.make(f"{d}/{d}.mkv")
        self.make(f"{d}/{d}.srt", 10)
        before = self.names()
        self.run_cli(str(self.tmp))
        self.assertNotEqual(before, self.names())
        self.run_cli("undo")
        self.assertEqual(before, self.names())

    def test_sidecars_of_similar_names_are_left_alone(self):
        d = "f/Der.Leuchtturm.1981"
        for name in (f"{d}.mkv", f"{d}.ger.srt", f"{d}-poster.jpg", f"{d}s.srt", f"{d} 3.de.srt",
                     f"{d}.Extended.mkv", f"{d}.Extended.ger.srt"):
            self.make(name)
        got = [p.name for p in t.sidecars(self.tmp / f"{d}.mkv")]
        self.assertEqual(got, ["Der.Leuchtturm.1981-poster.jpg", "Der.Leuchtturm.1981.ger.srt"])
        got = [p.name for p in t.sidecars(self.tmp / f"{d}.Extended.mkv")]
        self.assertEqual(got, ["Der.Leuchtturm.1981.Extended.ger.srt"])

    def test_undo_never_overwrites_a_new_file(self):
        name = "f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        self.make(f"{name}.mkv")
        self.run_cli(str(self.tmp))
        new = self.tmp / f"{name}.mkv"
        new.write_bytes(b"new")
        rc, _ = self.run_cli("undo")
        self.assertEqual(rc, 1)
        self.assertEqual(new.read_bytes(), b"new")
        self.assertTrue((self.tmp / f"{name} [tmdbid-387].mkv").exists())
        new.unlink()  # out of the way: the same undo works now
        rc, _ = self.run_cli("undo")
        self.assertEqual(rc, 0)
        self.assertTrue(new.exists())

    def _tag_on_a_drive(self):
        """Two tagged films in folders of their own, on a drive at drive/."""
        drive = (self.tmp / "drive").resolve()
        ismount = os.path.ismount
        patch = mock.patch("os.path.ismount",
                           lambda p: ismount(p) or (Path(p) == drive and drive.exists()))
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("Der.Leuchtturm.1981", "The.Glass.Harbor.1999"):
            self.make(f"drive/{name}/{name}.German.1080p.BluRay.x264-GRP.mkv")
        before = self.names()
        self.run_cli(str(drive))
        return drive, before

    def test_undo_keeps_the_log_while_the_drive_is_away(self):
        drive, before = self._tag_on_a_drive()
        log = t.LOG_FILE.read_text()
        drive.rename(drive.with_name("unplugged"))
        for argv in (["-n", "undo"], ["undo"], ["undo"]):
            rc, out = self.run_cli(*argv)
            self.assertEqual(rc, 1)
            self.assertIn("not reachable, kept in the log", out)
            self.assertIn("0 rename(s) undone", out)
            self.assertEqual(t.LOG_FILE.read_text(), log)
        drive.with_name("unplugged").rename(drive)
        rc, _ = self.run_cli("undo")
        self.assertEqual(rc, 0)
        self.assertEqual(before, self.names())
        self.assertEqual(t.LOG_FILE.read_text(), "")

    def test_undo_drops_a_deleted_film_and_does_the_rest(self):
        drive, _ = self._tag_on_a_drive()
        shutil.rmtree(drive / "Der.Leuchtturm.1981")
        rc, out = self.run_cli("undo")
        self.assertEqual(rc, 0)
        self.assertIn("no longer there, dropped from the log", out)
        self.assertIn("1 rename(s) undone", out)
        self.assertEqual(t.LOG_FILE.read_text(), "")

    def test_undo_understands_a_log_without_drives(self):
        """Written by an older version: an emptied folder may be an unmounted share."""
        (self.tmp / "share").mkdir()
        old = {"run": "1", "from": str(self.tmp / "share/Film.mkv"),
               "to": str(self.tmp / "share/Film [tmdbid-1].mkv")}
        t.LOG_FILE.write_text(json.dumps(old) + "\n")
        rc, _ = self.run_cli("undo")
        self.assertEqual(rc, 1)
        self.assertNotEqual(t.LOG_FILE.read_text(), "")
        (self.tmp / "share/Other.mkv").write_text("x")
        rc, _ = self.run_cli("undo")
        self.assertEqual(rc, 0)
        self.assertEqual(t.LOG_FILE.read_text(), "")

    def test_undo_keeps_what_it_could_not_rename(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp))
        log = t.LOG_FILE.read_text()
        with mock.patch.object(Path, "rename", side_effect=PermissionError("read-only")):
            rc, out = self.run_cli("undo")
        self.assertEqual(rc, 1)
        self.assertIn("0 rename(s) undone", out)
        self.assertEqual(t.LOG_FILE.read_text(), log)

    def test_a_failed_rename_is_an_error_not_a_tag(self):
        name = "f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        video = self.make(f"{name}.mkv")
        self.make(f"{name}.ger.srt", 10)
        before = self.names()
        real = Path.rename

        def read_only(path, target):
            if path.suffix == ".mkv":
                raise PermissionError("read-only")
            return real(path, target)

        for argv in ([str(self.tmp)], ["--id", "387", str(video)]):
            with self.subTest(argv=argv[0]), mock.patch.object(Path, "rename", read_only):
                rc, out = self.run_cli(*argv)
                self.assertEqual(rc, 1)
                self.assertIn("0 tagged, 0 skipped, 1 errors", out)
                rc, out = self.run_cli("--json", *argv)
                (row,) = json.loads(out[out.index("{\n"):out.rindex("\n}") + 2])["files"]
                self.assertEqual((row["status"], row["error"]), ("error", "read-only"))
                self.assertEqual(before, self.names(), "sidecar renamed without its film")

    def test_undo_takes_back_only_the_last_run(self):
        self.make("a/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp / "a"))
        after_first = self.names()
        self.make("b/The.Glass.Harbor.1999.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp / "b"))
        self.run_cli("undo")
        self.assertEqual(after_first + ["b", "b/The.Glass.Harbor.1999.1080p.BluRay.x264-GRP.mkv"],
                         sorted(self.names()))

    def test_undo_dry_run_changes_nothing(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp))
        tagged = self.names()
        self.run_cli("-n", "undo")
        self.assertEqual(tagged, self.names())

    def test_unknown_option_is_refused(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        before = self.names()
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("--bogus", str(self.tmp))
        self.assertIn("unknown option: --bogus", str(cm.exception))
        self.assertEqual(before, self.names())

    def test_no_path_prints_usage(self):
        rc, out = self.run_cli()
        self.assertEqual(rc, 1)
        self.assertIn("tmdbtag [-n] check PATH", out)


class TestUnicodeFilenames(E2EBase):
    """macOS mixes NFC and NFD file names — visibly identical, different strings."""

    REL = "Der.Leuchtturm.1981.Ueber.German.1080p.BluRay.x264-GRP"

    def test_nfd_sidecar_is_found_and_renamed(self):
        """Regression: an NFD subtitle next to an NFC video was left behind, orphaned."""
        import unicodedata as ud
        base = "Der.Leuchtturm.1981.Blödsinn.German.1080p.BluRay.x264-GRP"
        video = self.make(f"x/{ud.normalize('NFC', base)}.mkv")
        srt = self.tmp / "x" / (ud.normalize("NFD", base) + ".ger.forced.srt")
        srt.write_text("x")

        found = t.sidecars(video)
        self.assertEqual([f.name for f in found], [srt.name],
                         "NFD sidecar not found")

    def test_mixed_normalization_slices_correctly(self):
        """Regression: the length index cut into the name at every umlaut."""
        import unicodedata as ud
        base = "Film.mit.Ümläüten.2009"
        video = self.make(f"x/{ud.normalize('NFC', base)}.mkv", 10)
        srt = self.tmp / "x" / (ud.normalize("NFD", base) + ".ger.srt")
        srt.write_text("x")
        self.assertEqual(t.sidecar_rest(video, srt), ".ger.srt")

    def test_end_to_end_with_nfd_sidecar(self):
        import unicodedata as ud
        base = ud.normalize("NFC", "Der.Leuchtturm.1981.Blödsinn.German.1080p.BluRay.x264-GRP")
        self.make(f"x/{base}.mkv")
        (self.tmp / "x" / (ud.normalize("NFD", base) + ".ger.srt")).write_text("x")
        self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn(f"x/{base} [tmdbid-387].mkv", got)
        self.assertIn(f"x/{base} [tmdbid-387].ger.srt", got)

    def test_output_names_are_nfc(self):
        import unicodedata as ud
        base = ud.normalize("NFD", "Der.Leuchtturm.1981.Blödsinn.German.1080p-GRP")
        self.make(f"x/{base}.mkv")
        self.run_cli(str(self.tmp))
        new = next(p for p in (self.tmp / "x").iterdir() if p.suffix == ".mkv")
        self.assertEqual(new.name, ud.normalize("NFC", new.name),
                         "target name is not NFC-normalized")


class TestUnattended(E2EBase):
    """Without a terminal (cron, pipe) everything runs through — no input(), no abort."""

    def test_uncertain_match_is_skipped_not_prompted(self):
        # "Ironbridges 1979" doesn't exist (Ironbridge=1979, Ironbridges=1986) -> uncertain
        self.make("f/Ironbridges.1979.Special.Edition.German.DL.1080p.BluRay.x264-GRP.mkv")
        with mock.patch("builtins.input",
                        side_effect=AssertionError("asked interactively without a terminal")):
            _, out = self.run_cli(str(self.tmp))
        self.assertIn("f/Ironbridges.1979.Special.Edition.German.DL.1080p.BluRay.x264-GRP.mkv",
                      self.names())
        self.assertIn("1 skipped", out)

    def test_uncertain_match_is_offered_in_a_terminal(self):
        self.make("f/Ironbridges.1979.Special.Edition.German.1080p-GRP.mkv")
        with mock.patch("builtins.input", return_value="s") as ask, \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            self.run_cli(str(self.tmp))
        self.assertTrue(ask.called, "not asked in a terminal")

    def test_confident_matches_are_tagged_without_asking(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.make("f/Ironbridges.1979.Special.Edition.German.1080p-GRP.mkv")
        self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv", got)
        self.assertIn("f/Ironbridges.1979.Special.Edition.German.1080p-GRP.mkv", got)

    def test_network_error_skips_file_and_continues(self):
        """One hiccup must not kill a whole run over thousands of files."""
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-AAA.mkv")
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-ZZZ.mkv")
        calls = {"n": 0}
        real = t.Tmdb._get

        def flaky(self, path, **p):
            calls["n"] += 1
            if calls["n"] == 1:
                raise t.TmdbUnavailable("connection dropped")
            return real(self, path, **p)

        t.Tmdb._get = flaky
        try:
            rc, out = self.run_cli(str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertEqual(rc, 0)
        self.assertIn("1 errors", out)
        # the second file was processed anyway
        self.assertIn("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-ZZZ [tmdbid-387].mkv",
                      self.names())

    def test_aborts_after_five_consecutive_errors(self):
        for i in range(9):
            self.make(f"f/Film{i}.Der.Leuchtturm.1981.German.1080p-GRP.mkv")

        def dead(self, path, **p):
            raise t.TmdbUnavailable("no network")

        real, t.Tmdb._get = t.Tmdb._get, dead
        try:
            rc, out = self.run_cli(str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertEqual(rc, 0)
        self.assertIn("Five consecutive errors", out)

    def test_tagged_files_summarised_not_listed(self):
        """Many 'skipped' lines would otherwise bury the actual work."""
        for i in range(5):
            self.make(f"f/Film{i}.1999 [tmdbid-{600+i}].mkv")
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        _, out = self.run_cli(str(self.tmp))
        self.assertIn("5 already tagged", out)
        self.assertNotIn("already tagged → skipped\n[", out)
        self.assertIn("1 to process", out)
        self.assertIn("[1/1]", out)          # the counter only counts real work

    def test_nothing_to_do_exits_early(self):
        self.make("f/Film.1999 [tmdbid-603].mkv")
        rc, out = self.run_cli(str(self.tmp))
        self.assertEqual(rc, 0)
        self.assertIn("Nothing to do", out)

    def test_apple_double_files_ignored(self):
        """macOS creates ._Name sidecars on SMB — no stat() for them."""
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP.mkv")
        (self.tmp / "f" / "._Der.Leuchtturm.1981.German.1080p-GRP.mkv").write_bytes(b"x" * 100)
        got = t.collect([str(self.tmp)], 0)
        self.assertTrue(all(not p.name.startswith("._") for p in got), got)

    def test_progress_counter_shown(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP.mkv")
        _, out = self.run_cli(str(self.tmp))
        self.assertIn("[1/1]", out)


class TestCheck(E2EBase):
    def test_verify_accepts_correct_tag(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv")
        rc, out = self.run_cli("check", str(self.tmp))
        self.assertEqual(rc, 0)
        self.assertIn("plausible", out)

    def test_verify_flags_wrong_title(self):
        # the tag points to Der Leuchtturm (#387), the file is an entirely different film
        self.make("f/The.Glass.Harbor.1999.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv")
        rc, out = self.run_cli("check", str(self.tmp))
        self.assertIn("1 of 1 suspect", out)
        self.assertIn("title mismatch", out)

    def test_verify_accepts_german_subtitle_suffix(self):
        """False alarm class: the file carries an addition TMDB doesn't list."""
        self.assertTrue(t.title_agrees("47 Alles ist anders als gedacht", "47"))
        self.assertTrue(t.title_agrees("Hanna Bergs Der Morast", "Der Morast"))
        self.assertTrue(t.title_agrees("Der Morast", "Hanna Bergs Der Morast"))
        self.assertTrue(t.title_agrees("7KM Sieben Kilometer", "7km"))

    def test_sequel_numbering_roman_or_arabic(self):
        """From the run over the collection: 'Der Hafen 02' vs 'Der Hafen - Teil II'."""
        self.assertTrue(t.title_agrees("Der Hafen 02", "Der Hafen - Teil II"))
        self.assertTrue(t.title_agrees("Der Hafen 03", "Der Hafen - Teil III"))
        self.assertTrue(t.title_agrees("Bruno 4", "Bruno IV"))
        # single letters stay untouched
        self.assertEqual(t.norm("Agent X"), "agent x")

    def test_verify_still_rejects_different_films(self):
        self.assertFalse(t.title_agrees("The Glass Harbor", "Der Leuchtturm"))
        self.assertFalse(t.title_agrees("Skyman", "Nightwolf Rising"))
        # too short to count as contained
        self.assertFalse(t.title_agrees("Ob", "Obelisk"))

    def test_verify_accepts_tag_with_extra_title_words(self):
        self.make("f/47.Alles.ist.anders.als.gedacht.1998.German.1080p-GRP "
                  "[tmdbid-387].mkv")
        real = t.Tmdb._get

        def as_23(self, path, **p):
            if path.startswith("/movie/"):
                return {"id": 387, "title": "47", "original_title": "47",
                        "release_date": "1998-01-01"}
            return real(self, path, **p)

        t.Tmdb._get = as_23
        try:
            _, out = self.run_cli("check", str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertIn("plausible", out)

    def test_verify_flags_wrong_year(self):
        self.make("f/Der.Leuchtturm.2015.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("suspect", out)
        self.assertIn("year 2015", out)

    def test_verify_flags_unknown_id(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-999999].mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("does not exist on TMDB", out)

    def test_verify_flags_nfo_that_overrides_filename(self):
        """The file name carries #405775, the NFO alongside #106646 — and Jellyfin
        takes the NFO, so the film stays mismatched."""
        v = self.make("f/The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv")
        v.with_suffix(".nfo").write_text(
            '<?xml version="1.0"?>\n<movie>\n  <title>The Copper Market</title>\n'
            "  <tmdbid>106646</tmdbid>\n</movie>\n", encoding="utf-8")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("NFO overrides the filename", out)
        self.assertIn("106646", out)
        self.assertIn("1 NFO(s) set aside", out)

    def test_fix_nfo_sets_the_contradicting_file_aside(self):
        v = self.make("f/The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv")
        nfo = v.with_suffix(".nfo")
        nfo.write_text("<movie><tmdbid>106646</tmdbid></movie>", encoding="utf-8")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertFalse(nfo.exists(), "NFO is still in the way")
        self.assertTrue(nfo.with_suffix(".nfo.bak").exists(), "no backup created")
        self.assertIn("NFO set aside", out)

    def test_fix_nfo_is_undoable(self):
        v = self.make("f/The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv")
        nfo = v.with_suffix(".nfo")
        nfo.write_text("<movie><tmdbid>106646</tmdbid></movie>", encoding="utf-8")
        self.run_cli("check", str(self.tmp))
        self.run_cli("undo")
        self.assertTrue(nfo.exists(), "undo did not restore the NFO")

    def test_fix_nfo_dry_run_changes_nothing(self):
        v = self.make("f/The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv")
        nfo = v.with_suffix(".nfo")
        nfo.write_text("<movie><tmdbid>106646</tmdbid></movie>", encoding="utf-8")
        _, out = self.run_cli("-n", "check", str(self.tmp))
        self.assertTrue(nfo.exists(), "dry run moved the NFO")
        self.assertFalse(nfo.with_suffix(".nfo.bak").exists())
        self.assertIn("dry run", out)

    def test_fix_nfo_leaves_matching_nfos_alone(self):
        v = self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        nfo = v.with_suffix(".nfo")
        nfo.write_text("<movie><tmdbid>387</tmdbid></movie>", encoding="utf-8")
        self.run_cli("check", str(self.tmp))
        self.assertTrue(nfo.exists(), "correct NFO was touched")

    def test_fix_nfo_does_not_clobber_an_existing_backup(self):
        v = self.make("f/The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv")
        nfo = v.with_suffix(".nfo")
        nfo.write_text("<movie><tmdbid>106646</tmdbid></movie>", encoding="utf-8")
        old = nfo.with_suffix(".nfo.bak")
        old.write_text("older backup", encoding="utf-8")
        self.run_cli("check", str(self.tmp))
        self.assertEqual(old.read_text(), "older backup", "old backup overwritten")

    def test_verify_accepts_matching_nfo(self):
        v = self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        v.with_suffix(".nfo").write_text(
            '<?xml version="1.0"?>\n<movie>\n  <tmdbid>387</tmdbid>\n</movie>\n',
            encoding="utf-8")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("plausible", out)

    def test_nfo_id_read_from_uniqueid_form(self):
        """tmdbtag writes <uniqueid type="tmdb">, so does Jellyfin."""
        v = self.make("f/Film.2000 [tmdbid-42].mkv", 10)
        v.with_suffix(".nfo").write_text(
            '<movie><uniqueid type="tmdb" default="true">99</uniqueid></movie>',
            encoding="utf-8")
        got = t.nfo_tmdb_id(v)
        self.assertIsNotNone(got)
        self.assertEqual(got[1], 99)

    def test_scene_nfo_without_id_is_not_flagged(self):
        v = self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        v.with_suffix(".nfo").write_text("  ___ SCENE ASCII ART ___\n")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("plausible", out)

    def test_skipped_file_is_picked_up_by_the_next_run(self):
        """Instead of a report: whatever was skipped stays untagged and comes up
        again on the next run — everything else is already tagged by then."""
        self.make("f/Ironbridges.1979.Special.Edition.German.1080p-GRP.mkv")
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp))
        _, out = self.run_cli(str(self.tmp))
        self.assertIn("1 already tagged", out)
        self.assertIn("1 to process", out)
        self.assertFalse((t.CONFIG_DIR / "offen.jsonl").exists())


class TestParallelPrefetch(E2EBase):
    def _make_many(self, n=12):
        for i in range(n):
            self.make(f"f/Der.Leuchtturm.198{i%10}.German.1080p.BluRay.x264-G{i:02d}.mkv", 10)

    def test_requests_actually_overlap(self):
        """Proves concurrency, not just 'it doesn't crash'."""
        import threading
        live = {"now": 0, "peak": 0}
        lock = threading.Lock()
        real = t.Tmdb._get

        def slow(self, path, **p):
            with lock:
                live["now"] += 1
                live["peak"] = max(live["peak"], live["now"])
            time.sleep(0.05)
            try:
                return real(self, path, **p)
            finally:
                with lock:
                    live["now"] -= 1

        self._make_many()
        t.Tmdb._get = slow
        try:
            self.run_small(workers=6)
        finally:
            t.Tmdb._get = real
        self.assertGreater(live["peak"], 1,
                           f"requests ran one after another (peak={live['peak']})")

    def test_workers_1_stays_sequential(self):
        import threading
        live = {"now": 0, "peak": 0}
        lock = threading.Lock()
        real = t.Tmdb._get

        def slow(self, path, **p):
            with lock:
                live["now"] += 1
                live["peak"] = max(live["peak"], live["now"])
            time.sleep(0.01)
            try:
                return real(self, path, **p)
            finally:
                with lock:
                    live["now"] -= 1

        self._make_many(6)
        t.Tmdb._get = slow
        try:
            self.run_small(workers=1)
        finally:
            t.Tmdb._get = real
        self.assertEqual(live["peak"], 1)

    def test_prefetch_warms_cache_so_main_loop_refetches_nothing(self):
        """With the real _get and its cache: every search goes out once, and
        none from the main thread."""
        import threading
        searches = []

        def answer(req, timeout):
            if "/search/movie" in req.full_url:
                searches.append((req.full_url, threading.current_thread()))
            return io.BytesIO(b'{"results": []}')

        self._make_many(6)
        with mock.patch.object(t.Tmdb, "_get", self._real_get), \
                mock.patch("urllib.request.urlopen", answer):
            self.run_small()
        urls = [url for url, _ in searches]
        self.assertTrue(urls)
        self.assertEqual(len(urls), len(set(urls)), "asked twice despite the cache")
        self.assertNotIn(threading.main_thread(), [thread for _, thread in searches])

    def test_prefetch_error_does_not_abort_run(self):
        real = t.Tmdb._get
        state = {"n": 0}

        def flaky(self, path, **p):
            state["n"] += 1
            if state["n"] <= 2:
                raise t.TmdbUnavailable("hiccup during prefetch")
            return real(self, path, **p)

        self._make_many(6)
        t.Tmdb._get = flaky
        try:
            rc, _ = self.run_small()
        finally:
            t.Tmdb._get = real
        self.assertEqual(rc, 0)


class TestRuntimeTiebreaker(E2EBase):
    """Runtime separates films of the same name where title and year don't help."""

    ODILA = [
        {"id": 1038263, "title": "Odila", "original_title": "Odila",
         "release_date": "2024-08-29", "popularity": 3.8},      # biopic, 123 min
        {"id": 1243381, "title": "Odila", "original_title": "Odile",
         "release_date": "2024-12-06", "popularity": 3.0},      # biblical film, 112 min
    ]
    RUNTIMES = {1038263: 123, 1243381: 112}

    def _tmdb(self):
        class Fake:
            lang = "de-DE"
            def details(self, mid):
                return {"id": mid, "runtime": TestRuntimeTiebreaker.RUNTIMES.get(mid)}
        return Fake()

    def test_nfo_runtime_is_used(self):
        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>112</runtime></movie>")
        self.assertEqual(t.media_duration(v), 112)

    def test_picks_candidate_matching_the_file(self):
        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>112</runtime></movie>")
        got = t.by_runtime(self._tmdb(), self.ODILA, v)
        self.assertIsNotNone(got, "no candidate picked")
        self.assertEqual(got[1]["id"], 1243381, "wrong film picked")

    def test_picks_the_other_one_for_a_longer_file(self):
        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>123</runtime></movie>")
        got = t.by_runtime(self._tmdb(), self.ODILA, v)
        self.assertEqual(got[1]["id"], 1038263)

    def test_declines_when_two_candidates_are_close(self):
        """An 11 min gap is too little — then a human should decide."""
        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>118</runtime></movie>")
        self.assertIsNone(t.by_runtime(self._tmdb(), self.ODILA, v))

    def test_title_breaks_the_tie_when_runtimes_collide(self):
        """Next to 'Odila' (112 min) there is 'Salve Odila' (111 min): runtime
        alone is not enough, the title has to help decide."""
        cands = self.ODILA + [{"id": 1247597, "title": "Salve Odila",
                               "original_title": "Salve Odila",
                               "release_date": "2024-01-01", "popularity": 2.0}]
        rt = {**self.RUNTIMES, 1247597: 111}

        class Fake:
            lang = "de-DE"
            def details(self, mid): return {"id": mid, "runtime": rt.get(mid)}

        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>112</runtime></movie>")
        got = t.by_runtime(Fake(), cands, v, "Odila", 2024)
        self.assertIsNotNone(got, "the title should have decided")
        self.assertEqual(got[1]["id"], 1243381)

    def test_declines_when_runtime_and_title_both_tie(self):
        """Two namesakes of the same length — nothing may be guessed here."""
        twins = [
            {"id": 1, "title": "Odila", "original_title": "Odila",
             "release_date": "2024-01-01", "popularity": 3.0},
            {"id": 2, "title": "Odila", "original_title": "Odila",
             "release_date": "2024-06-01", "popularity": 3.1},
        ]

        class Fake:
            lang = "de-DE"
            def details(self, mid): return {"id": mid, "runtime": 112}

        v = self.make("f/Odila.2024.German-GRP.mkv", 10)
        v.with_suffix(".nfo").write_text("<movie><runtime>112</runtime></movie>")
        self.assertIsNone(t.by_runtime(Fake(), twins, v, "Odila", 2024))

    def test_declines_without_a_known_duration(self):
        v = self.make("f/Odila.2024.German-GRP.avi", 10)   # no header, no NFO
        self.assertIsNone(t.by_runtime(self._tmdb(), self.ODILA, v))

    def test_reads_real_mkv_header(self):
        """A real Matroska header: Segment > Info > TimecodeScale + Duration."""
        def vint(n):                       # size as a 1-byte EBML number
            return bytes([0x80 | n])
        dur = struct.pack(">d", 112 * 60 * 1000.0)     # ms at scale 1e6
        info = (b"\x2a\xd7\xb1" + vint(4) + (1_000_000).to_bytes(4, "big")
                + b"\x44\x89" + vint(8) + dur)
        segment = b"\x15\x49\xa9\x66" + vint(len(info)) + info
        body = b"\x18\x53\x80\x67" + vint(len(segment)) + segment
        v = self.tmp / "f" / "Film.mkv"
        v.parent.mkdir(parents=True, exist_ok=True)
        v.write_bytes(b"\x1a\x45\xdf\xa3" + vint(1) + b"\x00" + body)
        self.assertEqual(t.media_duration(v), 112)

    def test_reads_real_mp4_header(self):
        mvhd = (b"\x00\x00\x00\x00" + b"\x00" * 8
                + (1000).to_bytes(4, "big") + (90 * 60 * 1000).to_bytes(4, "big"))
        mvhd_atom = (len(mvhd) + 8).to_bytes(4, "big") + b"mvhd" + mvhd
        moov = (len(mvhd_atom) + 8).to_bytes(4, "big") + b"moov" + mvhd_atom
        v = self.tmp / "f" / "Film.mp4"
        v.parent.mkdir(parents=True, exist_ok=True)
        v.write_bytes(moov)
        self.assertEqual(t.media_duration(v), 90)

    def test_garbage_file_does_not_raise(self):
        v = self.make("f/Broken.mkv", 4096)      # null bytes, no valid header
        self.assertIsNone(t.media_duration(v))

    def test_verify_flags_grossly_wrong_runtime(self):
        v = self.make("f/Der.Leuchtturm.1981.German-GRP [tmdbid-387].mkv")
        v.with_suffix(".nfo").write_text(
            "<movie><tmdbid>387</tmdbid><runtime>22</runtime></movie>")
        real = t.Tmdb._get

        def with_runtime(self, path, **p):
            d = dict(real(self, path, **p))
            if path.startswith("/movie/"):
                d["runtime"] = 149
            return d

        t.Tmdb._get = with_runtime
        try:
            _, out = self.run_cli("check", str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertIn("runtime 22 min vs TMDB 149 min", out)

    def test_verify_tolerates_extended_cut(self):
        v = self.make("f/Der.Leuchtturm.1981.EXTENDED.German-GRP [tmdbid-387].mkv")
        v.with_suffix(".nfo").write_text(
            "<movie><tmdbid>387</tmdbid><runtime>168</runtime></movie>")
        real = t.Tmdb._get

        def with_runtime(self, path, **p):
            d = dict(real(self, path, **p))
            if path.startswith("/movie/"):
                d["runtime"] = 149
            return d

        t.Tmdb._get = with_runtime
        try:
            _, out = self.run_cli("check", str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertIn("plausible", out)


class TestSafety(E2EBase):
    """Guarantees one has to be able to rely on."""

    def test_dry_run_still_shows_what_would_happen(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        _, out = self.run_cli("-n", str(self.tmp))
        self.assertIn("[tmdbid-387]", out)
        self.assertIn("dry run", out)

    def test_dry_run_never_renames_or_logs(self):
        v = self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        before = self.names()
        self.run_cli("-n", str(self.tmp))
        self.assertEqual(before, self.names(), "dry run changed files")
        self.assertFalse(t.LOG_FILE.exists(), "dry run wrote to the undo log")

    def test_overlong_name_is_truncated(self):
        """Otherwise the rename fails at the file system limit."""
        stem = "A" * 300
        out = t.new_stem(stem, t.build_tag(387))
        self.assertLessEqual(len(out.encode("utf-8")), 200)
        self.assertTrue(out.endswith("A [tmdbid-387]"), out)

    def test_shortening_keeps_characters_whole(self):
        for char in ("ü", "漢", "🎬", "q\u0323", "👩\u200d🚀"):
            for limit in range(20, 40):
                with self.subTest(char=char, limit=limit):
                    out = t.shorten(char * 30, limit)
                    self.assertLessEqual(len(out.encode("utf-8")), limit)
                    self.assertTrue(out)
                    self.assertEqual(out, char * (len(out) // len(char)))

    LONG = "Der.Leuchtturm.1981.German.1080p.BluRay.x264-"

    def test_long_names_keep_their_tag(self):
        for size in (186, 195, 240):
            name = self.LONG.ljust(size, "G")
            with self.subTest(size=size):
                self.make(f"{size}/{name}.mkv")
                self.make(f"{size}/{name}.ger.srt", 10)
                before = self.names()
                self.run_cli(str(self.tmp / str(size)))
                (srt, video) = sorted(p.name for p in (self.tmp / str(size)).iterdir())
                self.assertTrue(video.endswith("G [tmdbid-387].mkv"), video)
                self.assertEqual(srt, video[:-4] + ".ger.srt")
                # tagged now: neither another run nor the same id changes it
                after = self.names()
                _, out = self.run_cli(str(self.tmp / str(size)))
                self.assertIn("Nothing to do", out)
                self.run_cli("--id", "387", str(self.tmp / str(size) / video))
                self.assertEqual(after, self.names())
                self.run_cli("undo")
                self.assertEqual(before, self.names())

    def test_a_tag_cut_off_by_an_older_version_is_replaced(self):
        name = self.LONG.ljust(180, "G")
        for i, cut in enumerate(("[", "[tmd", "[tmdbid-", "[tmdbid-38")):
            with self.subTest(cut=cut):
                self.make(f"{i}/{name} {cut}.mkv")
                self.make(f"{i}/{name} {cut}.ger.srt", 10)
                self.run_cli(str(self.tmp / str(i)))
                self.assertEqual(sorted(p.name for p in (self.tmp / str(i)).iterdir()),
                                 [f"{name} [tmdbid-387].ger.srt", f"{name} [tmdbid-387].mkv"])

    def test_sanitize_never_yields_an_empty_name(self):
        for bad in ["..", ".", "   ", "///", "\x00"]:
            self.assertTrue(t.sanitize(bad), f"empty name from {bad!r}")

    def test_sanitize_cannot_escape_the_directory(self):
        for bad in ["../../etc/passwd", "a/b", "/absolute"]:
            self.assertNotIn("/", t.sanitize(bad))

    def test_config_file_is_not_world_readable(self):
        t.CONFIG_FILE = self.tmp / "config.json"
        with redirect_stdout(io.StringIO()):
            t.save_key("secret123")
        self.assertEqual(oct(t.CONFIG_FILE.stat().st_mode)[-3:], "600")

    def test_key_is_asked_for_on_first_run(self):
        """No key stored: ask in the terminal (without echo) and store it."""
        t.CONFIG_FILE = self.tmp / "config.json"
        with mock.patch("getpass.getpass", return_value="  abc123  "), \
                mock.patch.object(sys.stdin, "isatty", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=True), \
                redirect_stdout(io.StringIO()):
            key = self._saved["load_key"]()
        self.assertEqual(key, "abc123")
        self.assertEqual(json.loads(t.CONFIG_FILE.read_text())["api_key"], "abc123")

    def test_no_key_without_terminal_fails_clearly(self):
        t.CONFIG_FILE = self.tmp / "config.json"
        with mock.patch.object(sys.stdin, "isatty", return_value=False), \
                mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as cm:
                self._saved["load_key"]()
        self.assertIn("TMDB_API_KEY", str(cm.exception))
        self.assertFalse(t.CONFIG_FILE.exists())

    def test_empty_prompted_key_is_refused(self):
        t.CONFIG_FILE = self.tmp / "config.json"
        with mock.patch("getpass.getpass", return_value=""), \
                mock.patch.object(sys.stdin, "isatty", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=True), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                self._saved["load_key"]()

    def test_collect_does_not_follow_symlinks_out_of_the_tree(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "Stranger.2000.1080p-GRP.mkv").write_bytes(b"0" * (60 * 1024 * 1024))
        lib = self.tmp / "lib"
        lib.mkdir()
        try:
            (lib / "link").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not supported")
        got = t.collect([str(lib)], 0)
        self.assertEqual(got, [], f"symlink followed: {got}")


class TestRetag(E2EBase):
    """Passing a tagged file directly means: re-identify it."""

    def _details(self, movie):
        real = t.Tmdb._get
        return mock.patch.object(t.Tmdb, "_get", lambda s, path, **p: (
            movie if path.startswith("/movie/") else real(s, path, **p)))

    def _pick_id(self, mid):
        return (mock.patch("builtins.input", side_effect=["i", str(mid)]),
                mock.patch.object(sys.stdin, "isatty", return_value=True))

    def test_replaces_an_existing_tag(self):
        v = self.make("f/Iron.Web.2023-GRP [tmdbid-1173580].mkv")
        a, b = self._pick_id(901121)
        with self._details({"id": 901121, "title": "Iron Web", "runtime": 135}), a, b:
            self.run_cli(str(v))
        got = self.names()
        self.assertIn("f/Iron.Web.2023-GRP [tmdbid-901121].mkv", got)
        self.assertNotIn("f/Iron.Web.2023-GRP [tmdbid-1173580].mkv", got)
        self.assertEqual(sum("tmdbid" in n for n in got), 1)

    def test_same_id_is_a_no_op(self):
        """Otherwise unique_path appends ' (2)' although there is nothing to do."""
        v = self.make("f/Overpass.1986.German-GRP [tmdbid-64690].mkv")
        a, b = self._pick_id(64690)
        with self._details({"id": 64690, "title": "Overpass", "runtime": 100}), a, b:
            self.run_cli(str(v))
        self.assertEqual(self.names(), ["f", "f/Overpass.1986.German-GRP [tmdbid-64690].mkv"])

    def test_sidecars_do_not_collect_a_second_tag(self):
        """Regression: the old tag was also in the sidecar rest and got
        appended to the new one."""
        v = self.make("f/Overpass.1986.German-GRP [tmdbid-1].mkv")
        (v.parent / "Overpass.1986.German-GRP [tmdbid-1].ger.srt").write_text("x")
        a, b = self._pick_id(64690)
        with self._details({"id": 64690, "title": "Overpass", "runtime": 100}), a, b:
            self.run_cli(str(v))
        for n in self.names():
            self.assertLessEqual(n.count("tmdbid"), 1, f"double tag: {n}")
        self.assertIn("f/Overpass.1986.German-GRP [tmdbid-64690].ger.srt", self.names())

    def test_folder_scan_leaves_tagged_files_alone(self):
        self.make("f/Overpass.1986.German-GRP [tmdbid-1].mkv")
        with mock.patch("builtins.input",
                        side_effect=AssertionError("folder scan asked")):
            _, out = self.run_cli(str(self.tmp))
        self.assertIn("Nothing to do", out)

    def test_strip_tag_closes_the_gap(self):
        self.assertEqual(t.strip_tag("Film.2000-GRP [tmdbid-1]"), "Film.2000-GRP")
        self.assertEqual(t.strip_tag(" [tmdbid-1].ger.srt"), ".ger.srt")
        self.assertEqual(t.strip_tag("A [tmdbid-1] [imdbid-tt7] B"), "A B")


class TestTvHint(E2EBase):
    """Miniseries often have no film entry — then the most similar film
    must not be tagged."""

    def test_episode_marker_detected(self):
        for name in ("Glass.Harbor.S01E03.German.1080p.WEB-GRP",
                     "grp-glass.harbor.e07.1080p",
                     "Glass Harbor - s2e11 - Nebel"):
            self.assertTrue(t.is_episode(name), name)
        for name in ("Glass.Harbor.1999.German.1080p.BluRay-GRP",
                     "Der.Leuchtturm.1981.Season.Finale.German-GRP",
                     "E1.1999.German.1080p-GRP"):
            self.assertFalse(t.is_episode(name), name)

    def test_episode_is_never_tagged_as_the_film(self):
        # "Glass Harbor" exists as a film — the episode still must not get it
        self.make("f/Glass.Harbor.S01E01.German.1080p.WEB.H264-GRP.mkv")
        _, out = self.run_cli(str(self.tmp))
        self.assertIn("shows library", out)
        self.assertIn("f/Glass.Harbor.S01E01.German.1080p.WEB.H264-GRP.mkv", self.names())

    def test_reports_a_series_instead_of_guessing_a_film(self):
        real = t.Tmdb._get

        def with_tv(self, path, **p):
            if path == "/search/tv":
                return {"results": [{"id": 19614, "name": "Ur",
                                     "original_name": "Primal",
                                     "first_air_date": "1990-11-18"}]}
            if path == "/search/movie":
                return {"results": []}
            return real(self, path, **p)

        t.Tmdb._get = with_tv
        try:
            self.make("f/Ur.1990.German.DL.1080p.BluRay.x264-GRP.mkv")
            _, out = self.run_cli(str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertIn("TV series #19614", out)
        self.assertIn("shows library", out)
        self.assertIn("f/Ur.1990.German.DL.1080p.BluRay.x264-GRP.mkv", self.names())

    def test_no_tv_lookup_when_the_film_matches(self):
        calls = []
        real = t.Tmdb._get

        def watch(self, path, **p):
            calls.append(path)
            return real(self, path, **p)

        t.Tmdb._get = watch
        try:
            self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
            self.run_cli(str(self.tmp))
        finally:
            t.Tmdb._get = real
        self.assertNotIn("/search/tv", calls, "needless TV search")


class TestDuplicateIds(E2EBase):
    def test_verify_reports_the_same_id_on_two_files(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        self.make("f/Der.Leuchtturm.1981.German.2160p-UHD [tmdbid-387].mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("1 duplicate id(s)", out)
        self.assertIn("id 387 on 2 files", out)

    def test_no_false_alarm_for_distinct_ids(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        self.make("f/The.Glass.Harbor.1999.German.1080p-GRP [tmdbid-603].mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertNotIn("duplicate", out)


class TestSidecarArgument(E2EBase):
    """In Finder the .srt, .nfo and .mkv sit side by side — whoever passes one
    of them means the film. Otherwise the sidecar itself would be renamed."""

    def test_sidecar_as_argument_resolves_to_the_video(self):
        v = self.make("f/Der.Leuchtturm.1981.German-GRP.mkv")
        srt = v.with_suffix(".ger.srt")
        srt.write_text("x")
        _, out = self.run_cli(str(srt))
        self.assertIn("using Der.Leuchtturm.1981.German-GRP.mkv instead", out)
        got = self.names()
        self.assertIn("f/Der.Leuchtturm.1981.German-GRP [tmdbid-387].mkv", got)
        self.assertIn("f/Der.Leuchtturm.1981.German-GRP [tmdbid-387].ger.srt", got)

    def test_lone_non_video_is_refused(self):
        stray = self.tmp / "f" / "notes.txt"
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text("x")
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            t.main([str(stray)])
        self.assertIn("not a video file", buf.getvalue())

    def test_resolve_video_picks_the_longest_matching_stem(self):
        d = self.tmp / "f"
        d.mkdir(exist_ok=True)
        (d / "Film.mkv").write_bytes(b"x")
        (d / "Film.2011.German.mkv").write_bytes(b"x")
        sc = d / "Film.2011.German.ger.srt"
        sc.write_text("x")
        self.assertEqual(t.resolve_video(sc).name, "Film.2011.German.mkv")

    def test_resolve_video_passes_videos_through(self):
        v = self.make("f/Film.2011.mkv", 10)
        self.assertEqual(t.resolve_video(v), v)


class TestMultiPart(E2EBase):
    """One film on two files: both rightly carry the same id."""

    def test_split_part_recognises_the_usual_forms(self):
        for stem, base, part in [
            ("Film.2000.German-GRP.CD1", "Film.2000.German-GRP", 1),
            ("Film.2000.German-GRP.cd2", "Film.2000.German-GRP", 2),
            ("Film 2000 - part1", "Film 2000", 1),
            ("Film.2000.Teil2", "Film.2000", 2),
            ("Film.2000.disc1.German", "Film.2000.German", 1),
            ("Film.CD1.2000", "Film.2000", 1),
            ("Film.Part.2.2004.CD1", "Film.Part.2.2004", 1),
        ]:
            with self.subTest(stem=stem):
                self.assertEqual(t.split_part(stem), (base, part))

    def test_split_part_leaves_normal_names_alone(self):
        for stem in ["Der.Leuchtturm.1981.German-GRP", "Harper's 11", "Reactor 2",
                     "Der.Film.Teil.2.2011.German-GRP", "Some.Film.Part.2.2004.1080p-GRP",
                     "Some Film Part 2 (2004)"]:
            self.assertEqual(t.split_part(stem), (stem, None))

    def test_both_parts_get_the_tag_and_a_part_suffix(self):
        for n in (1, 2):
            self.make(f"f/Der.Leuchtturm.1981.German.1080p-GRP.CD{n}.mkv")
        self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387] - part1.mkv", got)
        self.assertIn("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387] - part2.mkv", got)

    def test_verify_does_not_call_two_parts_a_duplicate(self):
        for n in (1, 2):
            self.make(f"f/Der.Leuchtturm.1981-GRP [tmdbid-387] - part{n}.mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertNotIn("duplicate", out)

    def test_verify_still_reports_a_real_duplicate(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p-GRP [tmdbid-387].mkv")
        self.make("f/Der.Leuchtturm.1981.German.2160p-UHD [tmdbid-387].mkv")
        _, out = self.run_cli("check", str(self.tmp))
        self.assertIn("duplicate", out)


class TestLanguageSwitch(E2EBase):
    """English is the default, TMDBTAG_LANG=de switches back."""

    def test_default_is_english(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        _, out = self.run_cli(str(self.tmp))
        self.assertIn("to process", out)
        self.assertIn("Done:", out)
        self.assertNotIn("zu bearbeiten", out)

    def test_german_via_env(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        real = t.LANG
        t.LANG = "de"
        try:
            _, out = self.run_cli(str(self.tmp))
        finally:
            t.LANG = real
        self.assertIn("zu bearbeiten", out)
        self.assertIn("Fertig:", out)

    def test_env_var_selects_german(self):
        for lang, text in (("de_DE", "unbekannte Option"), ("", "unknown option")):
            with self.subTest(lang=lang):
                run = subprocess.run(
                    [sys.executable, str(ROOT / "tmdbtag.py"), "--bogus"], capture_output=True,
                    env={**os.environ, "TMDBTAG_LANG": lang, "PYTHONIOENCODING": "utf-8"})
                self.assertIn(text, run.stderr.decode("utf-8"))

    def test_translation_keys_are_reachable(self):
        """A typo in a key would otherwise stay invisible: the English text
        simply falls through and the translation never applies."""
        src = (ROOT / "tmdbtag.py").read_text()
        body = src.split('def _(s: str) -> str:', 1)[1]
        missing = [k for k in t._DE
                   if k.split("{")[0].split("\n")[0][:22].strip() not in body]
        self.assertEqual(missing, [], f"unreachable translations: {missing}")


# --------------------------------------------------------------------------- #
# 2.2: --json, --id, NFOs after tagging, Jellyfin
# --------------------------------------------------------------------------- #

TWO_HARBORS = {
    "night harbor a": {"id": 9001, "title": "Night Harbor", "original_title": "Night Harbor",
                       "release_date": "1994-02-01", "popularity": 10,
                       "overview": "A ferry captain.", "runtime": 101},
    "night harbor b": {"id": 9002, "title": "Night Harbor", "original_title": "Night Harbor",
                       "release_date": "2011-06-01", "popularity": 9,
                       "overview": "A diver.", "runtime": 88},
}


def harbor_get(self, path, **p):
    """Two films of the same title: without a year in the name it stays open."""
    if path == "/search/movie" and "night harbor" in t.norm(p.get("query", "")):
        return {"results": list(TWO_HARBORS.values())}
    if path.startswith("/movie/9"):
        i = int(path.rsplit("/", 1)[-1])
        return next((v for v in TWO_HARBORS.values() if v["id"] == i), {})
    return fake_get(self, path, **p)


class JsonBase(E2EBase):
    def setUp(self):
        super().setUp()
        t.Tmdb._get = harbor_get

    def run_split(self, *argv):
        """stdout and stderr apart: in --json mode stdout must be the report alone."""
        sys.argv = ["tmdbtag", *argv]
        out, errs = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(errs):
            rc = t.main()
        return rc, out.getvalue(), errs.getvalue()


class TestJsonReport(JsonBase):
    def test_report_is_the_only_thing_on_stdout(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        _, out, errs = self.run_split("--json", str(self.tmp))
        report = json.loads(out)
        self.assertIn("to process", errs)
        self.assertEqual(report["dry_run"], False)
        (row,) = report["files"]
        self.assertEqual((row["status"], row["via"], row["id"]), ("match", "title", 387))
        self.assertTrue(row["renamed_to"].endswith("[tmdbid-387].mkv"))
        self.assertEqual(row["detected"], {"title": "Der Leuchtturm", "year": 1981})

    def test_uncertain_files_list_their_candidates_and_are_never_asked(self):
        self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        with mock.patch("builtins.input", side_effect=AssertionError("asked in --json mode")), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            _, out, _e = self.run_split("--json", str(self.tmp))
        (row,) = json.loads(out)["files"]
        self.assertEqual(row["status"], "uncertain")
        self.assertEqual({c["id"] for c in row["candidates"]}, {9001, 9002})
        self.assertEqual({c.get("runtime") for c in row["candidates"]}, {101, 88})
        self.assertIn("file_runtime", row)
        self.assertIn("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv", self.names())

    def test_a_missing_key_is_an_error_not_a_question(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        with mock.patch.object(t, "load_key", self._saved["load_key"]), \
                mock.patch("getpass.getpass", side_effect=AssertionError("asked in --json mode")), \
                mock.patch.object(sys.stdin, "isatty", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=True), \
                self.assertRaises(SystemExit) as cm:
            self.run_split("--json", str(self.tmp))
        self.assertIn("No TMDB API key", str(cm.exception))

    def test_dry_run_reports_but_changes_nothing(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        before = self.names()
        _, out, _e = self.run_split("-n", "--json", str(self.tmp))
        report = json.loads(out)
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["files"][0]["id"], 387)
        self.assertEqual(before, self.names())

    def test_episodes_and_already_tagged_are_reported(self):
        self.make("f/Some.Show.S01E02.German.1080p.WEB.x264-GRP.mkv")
        self.make("f/Glass.Harbor.1999.1080p-GRP [tmdbid-603].mkv")
        _, out, _e = self.run_split("--json", str(self.tmp))
        report = json.loads(out)
        self.assertEqual(report["already_tagged"], 1)
        self.assertEqual([r["status"] for r in report["files"]], ["episode"])

    def test_json_is_refused_for_check(self):
        with self.assertRaises(SystemExit):
            self.run_split("--json", "check", str(self.tmp))


class TestSetId(JsonBase):
    def test_tags_the_file_with_the_given_id(self):
        v = self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.ger.srt", 10)
        _, out = self.run_cli("--id", "9002", str(v))
        got = self.names()
        self.assertIn("f/Night.Harbor.German.1080p.BluRay.x264-GRP [tmdbid-9002].mkv", got)
        self.assertIn("f/Night.Harbor.German.1080p.BluRay.x264-GRP [tmdbid-9002].ger.srt", got)
        self.assertIn("1 tagged", out)

    def test_equals_form_and_sidecar_path_work(self):
        self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        nfo = self.tmp / "f/Night.Harbor.German.1080p.BluRay.x264-GRP.nfo"
        nfo.write_text("<movie><title>x</title></movie>")
        self.run_cli("--id=9001", str(nfo))
        self.assertIn("f/Night.Harbor.German.1080p.BluRay.x264-GRP [tmdbid-9001].mkv",
                      self.names())

    def test_replaces_an_existing_tag(self):
        v = self.make("f/Night.Harbor.German.1080p-GRP [tmdbid-9001].mkv")
        self.run_cli("--id", "9002", str(v))
        self.assertEqual(self.names(), ["f", "f/Night.Harbor.German.1080p-GRP [tmdbid-9002].mkv"])

    def test_unknown_id_is_refused(self):
        v = self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("--id", "123456", str(v))
        self.assertIn("does not exist", str(cm.exception))
        self.assertIn("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv", self.names())

    def test_folders_are_refused(self):
        self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("--id", "9001", str(self.tmp / "f"))
        self.assertIn("not folders", str(cm.exception))

    def test_bad_id_values_are_refused(self):
        for bad in (["--id"], ["--id", "abc", "x.mkv"], ["--id=0", "x.mkv"],
                    ["check", "--id", "5", "x"]):
            with self.subTest(argv=bad), self.assertRaises(SystemExit):
                self.run_cli(*bad)

    def test_dry_run_and_undo(self):
        v = self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        before = self.names()
        self.run_cli("-n", "--id", "9001", str(v))
        self.assertEqual(before, self.names())
        self.run_cli("--id", "9001", str(v))
        self.run_cli("undo")
        self.assertEqual(before, self.names())

    def test_gross_runtime_mismatch_is_warned_about(self):
        v = self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        with mock.patch.object(t, "media_duration", return_value=30):
            _, out, _e = self.run_split("--json", "--id", "9001", str(v))
        (row,) = json.loads(out)["files"]
        self.assertEqual(row["runtime_mismatch"], {"file": 30, "tmdb": 101})


class TestNfoAfterTagging(JsonBase):
    def test_contradicting_nfo_is_set_aside_when_tagging(self):
        d = "Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        self.make(f"f/{d}.mkv")
        (self.tmp / f"f/{d}.nfo").write_text("<movie><tmdbid>106646</tmdbid></movie>")
        _, out = self.run_cli(str(self.tmp))
        got = self.names()
        self.assertIn(f"f/{d} [tmdbid-387].mkv", got)
        self.assertIn(f"f/{d} [tmdbid-387].nfo.bak", got)
        self.assertNotIn(f"f/{d} [tmdbid-387].nfo", got)
        self.assertIn("106646", out)

    def test_agreeing_nfo_stays(self):
        d = "Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        self.make(f"f/{d}.mkv")
        (self.tmp / f"f/{d}.nfo").write_text("<movie><tmdbid>387</tmdbid></movie>")
        self.run_cli(str(self.tmp))
        self.assertIn(f"f/{d} [tmdbid-387].nfo", self.names())

    def test_dry_run_leaves_the_nfo(self):
        d = "Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        self.make(f"f/{d}.mkv")
        (self.tmp / f"f/{d}.nfo").write_text("<movie><tmdbid>106646</tmdbid></movie>")
        before = self.names()
        _, out = self.run_cli("-n", str(self.tmp))
        self.assertEqual(before, self.names())
        self.assertIn("NFO set aside", out)

    def test_undo_brings_the_nfo_back(self):
        d = "Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP"
        self.make(f"f/{d}.mkv")
        (self.tmp / f"f/{d}.nfo").write_text("<movie><tmdbid>106646</tmdbid></movie>")
        before = self.names()
        self.run_cli(str(self.tmp))
        self.run_cli("undo")
        self.assertEqual(before, self.names())


class FakeJellyfin:
    """Records what tmdbtag asks of Jellyfin; `fail` makes every call fail."""

    def __init__(self, movies=None, fail=None):
        self.calls, self._movies, self.fail = [], movies or {}, fail

    def __call__(self, method, path, **params):
        self.calls.append((method, path, params))
        if self.fail:
            raise t.JellyfinError(self.fail)
        if path == "/Items":
            return {"Items": [{"Id": i, "Path": p} for p, i in self._movies.items()]}
        if path == "/System/Info":
            return {"ServerName": "box", "Version": "12.0.0"}
        return {}


class TestJellyfin(JsonBase):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for k in ("JELLYFIN_URL", "JELLYFIN_API_KEY"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def configure(self):
        t.save_config({"api_key": "k", "jellyfin_url": "http://box:8096", "jellyfin_key": "j"})

    def test_nothing_is_sent_without_a_server(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        fake = FakeJellyfin()
        with mock.patch.object(t.Jellyfin, "_call", fake):
            _, out = self.run_cli(str(self.tmp))
        self.assertEqual(fake.calls, [])
        self.assertIn("Library → Scan", out)

    def test_a_scan_is_started_after_renames(self):
        self.configure()
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        fake = FakeJellyfin()
        with mock.patch.object(t.Jellyfin, "_call", fake):
            _, out = self.run_cli(str(self.tmp))
        self.assertEqual(fake.calls, [("POST", "/Library/Refresh", {})])
        self.assertIn("library scan started", out)
        self.assertNotIn("Library → Scan", out)

    def test_no_scan_in_a_dry_run_or_without_renames(self):
        self.configure()
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.make("f/Night.Harbor.German.1080p.BluRay.x264-GRP.mkv")
        fake = FakeJellyfin()
        with mock.patch.object(t.Jellyfin, "_call", fake):
            self.run_cli("-n", str(self.tmp))
            self.run_cli(str(self.tmp / "f" / "Night.Harbor.German.1080p.BluRay.x264-GRP.mkv"))
        self.assertEqual(fake.calls, [])

    def test_an_unreachable_server_does_not_fail_the_run(self):
        self.configure()
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        with mock.patch.object(t.Jellyfin, "_call", FakeJellyfin(fail="connection refused")):
            rc, out, _e = self.run_split("--json", str(self.tmp))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["jellyfin"], "error: connection refused")
        self.assertIn("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP [tmdbid-387].mkv",
                      self.names())

    def test_check_replaces_metadata_of_films_whose_nfo_went(self):
        self.configure()
        name = "The.Hollow.Gate.2017.German.1080p-GRP [tmdbid-405775].mkv"
        v = self.make(f"f/{name}")
        v.with_suffix(".nfo").write_text("<movie><tmdbid>106646</tmdbid></movie>")
        fake = FakeJellyfin(movies={f"/srv/media/Filme/{name}": "abc123",
                                    "/srv/media/Filme/Other.mkv": "zzz"})
        with mock.patch.object(t.Jellyfin, "_call", fake):
            _, out = self.run_cli("check", str(self.tmp))
        refresh = [c for c in fake.calls if c[1].endswith("/Refresh")]
        self.assertEqual(len(refresh), 1)
        method, path, params = refresh[0]
        self.assertEqual(path, "/Items/abc123/Refresh")
        self.assertEqual(params["ReplaceAllMetadata"], "true")
        self.assertIn("is being replaced", out)

    def test_undo_starts_a_scan(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-GRP.mkv")
        self.run_cli(str(self.tmp))
        self.configure()
        fake = FakeJellyfin()
        with mock.patch.object(t.Jellyfin, "_call", fake):
            self.run_cli("undo")
        self.assertEqual(fake.calls, [("POST", "/Library/Refresh", {})])

    def test_environment_wins_over_the_config(self):
        self.configure()
        with mock.patch.dict(os.environ, {"JELLYFIN_URL": "http://other:8096/",
                                          "JELLYFIN_API_KEY": "e"}):
            jf = t.jellyfin()
        self.assertEqual((jf.url, jf.key), ("http://other:8096", "e"))

    def test_setup_tests_the_server_and_keeps_the_tmdb_key(self):
        t.save_config({"api_key": "tmdb-key"})
        fake = FakeJellyfin()
        with mock.patch.object(t.Jellyfin, "_call", fake), \
                mock.patch("builtins.input", return_value="box:8096"), \
                mock.patch("getpass.getpass", return_value=" jf-key "), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            _, out = self.run_cli("jellyfin")
        cfg = json.loads(t.CONFIG_FILE.read_text())
        self.assertEqual(cfg, {"api_key": "tmdb-key", "jellyfin_url": "http://box:8096",
                               "jellyfin_key": "jf-key"})
        self.assertIn("box (Jellyfin 12.0.0)", out)
        self.assertEqual(oct(t.CONFIG_FILE.stat().st_mode)[-3:], "600")
        self.run_cli("jellyfin", "off")
        self.assertEqual(json.loads(t.CONFIG_FILE.read_text()), {"api_key": "tmdb-key"})

    def test_dry_run_leaves_the_settings_alone(self):
        self.configure()
        before = t.CONFIG_FILE.read_text()
        _, out = self.run_cli("-n", "jellyfin", "off")
        self.assertIn("dry run", out)
        self.assertEqual(t.CONFIG_FILE.read_text(), before)
        with mock.patch.object(t.Jellyfin, "_call", FakeJellyfin()), \
                mock.patch("builtins.input", return_value="other:8096"), \
                mock.patch("getpass.getpass", return_value="new-key"), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            _, out = self.run_cli("-n", "jellyfin")
        self.assertIn("nothing stored", out)
        self.assertEqual(t.CONFIG_FILE.read_text(), before)

    def test_setup_stores_nothing_when_the_server_refuses(self):
        with mock.patch.object(t.Jellyfin, "_call", FakeJellyfin(fail="API key rejected (401)")), \
                mock.patch("builtins.input", return_value="http://box:8096"), \
                mock.patch("getpass.getpass", return_value="bad"), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            with self.assertRaises(SystemExit) as cm:
                self.run_cli("jellyfin")
        self.assertIn("401", str(cm.exception))
        self.assertFalse(t.CONFIG_FILE.exists())

    def test_saving_the_tmdb_key_keeps_the_jellyfin_settings(self):
        self.configure()
        with redirect_stdout(io.StringIO()):
            t.save_key("new")
        cfg = json.loads(t.CONFIG_FILE.read_text())
        self.assertEqual((cfg["api_key"], cfg["jellyfin_key"]), ("new", "j"))

    def test_the_request_carries_the_token_header(self):
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_open(req, timeout):
            seen["url"], seen["method"] = req.full_url, req.get_method()
            seen["auth"] = req.get_header("Authorization")
            return Resp(b"")

        with mock.patch("urllib.request.urlopen", fake_open):
            t.Jellyfin("http://box:8096/", "tok").scan()
        self.assertEqual((seen["url"], seen["method"]), ("http://box:8096/Library/Refresh", "POST"))
        self.assertIn('Token="tok"', seen["auth"])


class TestTmdbClient(unittest.TestCase):
    """The real Tmdb._get, with only the network replaced."""

    FILM = {"id": 387, "title": "Der Leuchtturm"}

    def setUp(self):
        self.requests, self.answers = [], []
        for patch in (mock.patch("urllib.request.urlopen", self._open),
                      mock.patch.object(t.time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)

    def _open(self, req, timeout):
        self.requests.append(req)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, int):
            raise urllib.error.HTTPError(req.full_url, answer, "", {}, None)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

    def test_the_same_question_is_asked_once(self):
        self.answers = [self.FILM]
        tmdb = t.Tmdb("k")
        self.assertEqual(tmdb.details(387), tmdb.details(387))
        self.assertEqual(len(self.requests), 1)
        tmdb.details(388)
        self.assertEqual(len(self.requests), 2)

    def test_key_goes_into_the_address_and_token_into_the_header(self):
        self.answers = [self.FILM]
        t.Tmdb(" abc ").details(387)
        t.Tmdb("eyToken").details(387)
        key, token = self.requests
        self.assertIn("api_key=abc", key.full_url)
        self.assertIsNone(key.get_header("Authorization"))
        self.assertNotIn("eyToken", token.full_url)
        self.assertEqual(token.get_header("Authorization"), "Bearer eyToken")

    def test_empty_parameters_are_left_out(self):
        self.answers = [{"results": [self.FILM]}]
        self.assertEqual(t.Tmdb("k").search("Leuchtturm & Meer", None), [self.FILM])
        self.assertIn("query=Leuchtturm+%26+Meer", self.requests[0].full_url)
        self.assertNotIn("year", self.requests[0].full_url)

    def test_a_rejected_key_ends_the_run_with_a_hint(self):
        self.answers = [401]
        with self.assertRaises(SystemExit) as cm:
            t.Tmdb("k").details(387)
        self.assertIn("API key rejected", str(cm.exception))
        self.assertEqual(len(self.requests), 1)

    def test_not_found_is_an_empty_answer(self):
        self.answers = [404]
        self.assertEqual(t.Tmdb("k").details(1), {})
        self.assertEqual(len(self.requests), 1)

    def test_rate_limit_and_server_errors_are_tried_again(self):
        for hiccup in (429, 503, urllib.error.URLError("no route"), TimeoutError("slow")):
            with self.subTest(hiccup=hiccup):
                self.requests.clear()
                self.answers = [hiccup, hiccup, self.FILM]
                self.assertEqual(t.Tmdb("k").details(387), self.FILM)
                self.assertEqual(len(self.requests), 3)

    def test_three_failures_in_a_row_are_unavailable_and_not_remembered(self):
        for failure in (429, 503, urllib.error.URLError("no route")):
            with self.subTest(failure=failure):
                self.requests.clear()
                self.answers = [failure]
                tmdb = t.Tmdb("k")
                with self.assertRaises(t.TmdbUnavailable):
                    tmdb.details(387)
                self.assertEqual(len(self.requests), 3)
                self.answers = [self.FILM]
                self.assertEqual(tmdb.details(387), self.FILM)

    def test_other_refusals_are_not_repeated(self):
        self.answers = [403]
        with self.assertRaises(t.TmdbUnavailable):
            t.Tmdb("k").details(387)
        self.assertEqual(len(self.requests), 1)

    def test_a_connection_cut_off_halfway_is_tried_again(self):
        self.answers = [http.client.IncompleteRead(b"{"), self.FILM]
        self.assertEqual(t.Tmdb("k").details(387), self.FILM)
        self.assertEqual(len(self.requests), 2)

    def test_a_connection_that_stays_cut_off_is_unavailable(self):
        self.answers = [http.client.IncompleteRead(b"{")]
        with self.assertRaises(t.TmdbUnavailable):
            t.Tmdb("k").details(387)
        self.assertEqual(len(self.requests), 3)

    def test_anything_but_a_tmdb_answer_is_unavailable(self):
        for body in (b"<html>Please log in</html>", b"\xff\xfe", b"[]", b""):
            with self.subTest(body=body):
                self.answers = [body]
                with self.assertRaises(t.TmdbUnavailable):
                    t.Tmdb("k").details(387)

    def test_a_cut_off_jellyfin_answer_is_no_crash(self):
        self.answers = [http.client.IncompleteRead(b"{")]
        with self.assertRaises(t.JellyfinError):
            t.Jellyfin("http://box:8096", "k").scan()


class TestBrokenAnswers(E2EBase):
    def test_a_login_page_skips_the_file_instead_of_ending_the_run(self):
        self.make("f/Der.Leuchtturm.1981.German.1080p.BluRay.x264-AAA.mkv")
        self.make("f/The.Glass.Harbor.1999.1080p.BluRay.x264-GRP.mkv")
        film = DB["glass harbor"]
        t.Tmdb._get = self._real_get
        answers = [b"<html>Please log in</html>", json.dumps({"results": [film]}).encode()]
        with mock.patch("urllib.request.urlopen", lambda req, timeout: io.BytesIO(answers.pop(0))):
            rc, out = self.run_cli(str(self.tmp))
        self.assertIn("1 tagged, 0 skipped, 1 errors", out)
        self.assertIn("f/The.Glass.Harbor.1999.1080p.BluRay.x264-GRP [tmdbid-603].mkv", self.names())


class TestPicker(unittest.TestCase):
    def pick(self, *answers):
        with mock.patch("builtins.input", side_effect=answers), \
                mock.patch.object(t.Tmdb, "_get", fake_get), redirect_stdout(io.StringIO()):
            return t.ask_user([], t.Tmdb("k"))

    def test_new_search_by_letter_or_word(self):
        for word in ("n", "new", "neu", "NEW"):
            with self.subTest(word=word):
                self.assertEqual(self.pick(word, "Glass Harbor", "1")["id"], 603)

    def test_ctrl_d_ends_every_question_cleanly(self):
        for answers in ([EOFError], ["i", EOFError], ["n", EOFError], ["n", KeyboardInterrupt]):
            with self.subTest(answers=answers), self.assertRaises(SystemExit) as cm:
                self.pick(*answers)
            self.assertEqual(cm.exception.code, 1)
