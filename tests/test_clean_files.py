"""Tests for which ignored files may be deleted with a folder."""

from __future__ import annotations

import hermetic  # noqa: F401  (must come first)
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/traffic-control/scripts"))
import clean_check  # noqa: E402
import clean_files  # noqa: E402
from test_traffic_control import GitFixture  # noqa: E402

IGNORED = ".env*\nnode_modules\n.next/\ncoverage/\n.cache\ndist\nbuild/\n*.log\n.wrangler/\nsecrets/\n.DS_Store\nlink\n*.pyc\n*.sock\ncache/\n__pycache__/\n"


class PrivateFilesTests(GitFixture):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.repo.resolve()
        (self.repo / ".gitignore").write_text(IGNORED)
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-m", "Ignore")
        self.folder = self.base.resolve() / "work"
        self.git(self.repo, "worktree", "add", "-b", "work", str(self.folder))

    def put(self, name: str, text: str = "x", where: Path | None = None) -> Path:
        path = (where or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def found(self) -> list[str] | None:
        return clean_files.private_files(clean_check.git, self.folder, self.repo)

    def test_nothing_ignored(self) -> None:
        self.assertEqual(self.found(), [])

    def test_regenerable(self) -> None:
        for name in ("node_modules/a/.env", ".next/x", "a/__pycache__/b.pyc", ".DS_Store", "cache/node_modules/y", "cache/deep/z.pyc"):
            self.put(name)
        self.assertEqual(self.found(), [])

    def test_folders_and_logs_that_can_hold_the_only_copy(self) -> None:
        for name in ("dist/app.dmg", "build/notes.md", ".cache/db.sqlite", "coverage/report.html", "notes.log"):
            self.put(name)
        self.assertEqual(self.found(), [".cache", "build", "coverage", "notes.log"])  # dist goes to the Trash instead.
        for name in ("dist/app.dmg", "build/notes.md", ".cache/db.sqlite", "coverage/report.html", "notes.log"):
            self.put(name, where=self.repo)
        self.assertEqual(self.found(), [])

    def test_private(self) -> None:
        for name in (".env", ".wrangler/state/db.sqlite", "secrets/deep/.env", "app/.env.local"):
            self.put(name)
        self.assertEqual(self.found(), [".env", ".wrangler", "app", "secrets"])

    def test_private_file_beside_committed_ones(self) -> None:
        self.put("app/index.js")
        self.git(self.folder, "add", ".")
        self.git(self.folder, "commit", "-m", "App")
        self.put("app/.env")
        self.assertEqual(self.found(), ["app/.env"])

    def test_allowlisted_names_as_plain_files(self) -> None:
        for name in ("node_modules", "dist"):
            self.put(name)
        self.put(".DS_Store/notes")
        self.assertEqual(self.found(), [".DS_Store", "dist", "node_modules"])

    def test_private_file_in_a_build_folder_git_does_not_ignore(self) -> None:
        self.put(".vite/.env")  # Only the file inside is ignored.
        self.put(".vite/committed/.env.x")
        self.assertEqual(self.found(), [".vite"])
        self.put(".next/kept.js")
        self.git(self.folder, "add", "-f", ".next/kept.js")
        self.git(self.folder, "commit", "-m", "Built")
        self.put(".next/.env")
        self.assertEqual(self.found(), [".next/.env", ".vite"])

    def test_folder_that_ignores_itself(self) -> None:
        self.put(".venv/.gitignore", "*")
        self.put(".venv/lib/x")
        self.put("notes/.gitignore", "*")
        self.put("notes/mine")
        self.assertEqual(self.found(), ["notes"])

    def test_identical_copy_in_main(self) -> None:
        for name in (".env", "secrets/key", "cache/one"):
            self.put(name, "same")
            self.put(name, "same", self.repo)
        self.assertEqual(self.found(), [])
        self.put(".env", "diff")
        self.put("secrets/key", "longer than before")
        self.assertEqual(self.found(), [".env", "secrets"])
        self.put("cache/two")
        self.assertEqual(self.found(), [".env", "cache", "secrets"])

    def test_copy_in_main_must_be_its_own(self) -> None:
        mine = self.put(".env", "same")
        (self.repo / ".env").symlink_to(mine)
        self.put("secrets/key", "same")
        (self.repo / "secrets").symlink_to(self.folder / "secrets")
        self.assertEqual(self.found(), [".env", "secrets"])

    def test_symlinks_are_fine(self) -> None:
        outside = self.put("outside/.env", where=self.base)
        (self.folder / ".env").symlink_to(outside)
        (self.folder / "node_modules").symlink_to(outside.parent)
        (self.folder / "secrets").mkdir()
        (self.folder / "secrets/in").symlink_to(outside.parent)
        (self.folder / "link").symlink_to("nowhere")
        self.assertEqual(self.found(), [])

    def test_special_files_and_nested_projects_are_kept(self) -> None:
        for name in ("cache", "secrets"):
            (self.folder / name).mkdir()
        os.mkfifo(self.folder / "cache/b.log")
        self.git(self.base, "init", str(self.folder / "secrets/project"))
        self.assertEqual(self.found(), ["cache", "secrets"])

    def test_too_much_to_tell(self) -> None:
        for number in range(clean_files.WALK_LIMIT + 1):
            self.put(f"cache/{number}.pyc")
        self.assertEqual(self.found(), ["cache"])

    def test_cannot_tell(self) -> None:
        self.assertIsNone(clean_files.private_files(lambda *_: None, self.folder, self.repo))
        self.put("cache/shut/x.pyc")
        (self.folder / "cache/shut").chmod(0)
        self.addCleanup((self.folder / "cache/shut").chmod, 0o755)
        self.assertNotEqual(self.found(), [])

    def test_separate_projects_are_found_at_any_depth(self) -> None:
        self.assertEqual(clean_files.nested_project(self.folder), "")
        outside = self.base / "outside"
        self.git(self.base, "init", str(outside))
        (self.folder / "node_modules").mkdir()
        (self.folder / "node_modules/linked").symlink_to(outside)
        self.assertEqual(clean_files.nested_project(self.folder), "")
        for name, kind in ((".venv/src/one", "folder"), ("node_modules/a/b/two", "file"), (".next/three", "bare")):
            where = self.folder / name
            if kind == "file":
                self.put(f"{name}/.git", "gitdir: /elsewhere")
            else:
                self.git(self.base, "init", *(["--bare"] if kind == "bare" else []), str(where))
            self.assertEqual(clean_files.nested_project(self.folder), name)
            where.rename(self.base / kind)

    def test_a_walk_that_cannot_finish(self) -> None:
        self.put("node_modules/shut/x")
        (self.folder / "node_modules/shut").chmod(0)
        self.addCleanup((self.folder / "node_modules/shut").chmod, 0o755)
        self.assertIsNone(clean_files.nested_project(self.folder))
        (self.folder / "node_modules/shut").chmod(0o755)
        with mock.patch.object(clean_files, "WALK_SECONDS", -1):
            self.assertIsNone(clean_files.nested_project(self.folder))

    def test_words(self) -> None:
        self.assertEqual(clean_files.private_reason([]), "")
        self.assertIn("couldn't check", clean_files.private_reason(None))
        self.assertEqual(clean_files.private_reason([".env", ".wrangler"]), "It has files Git ignores (.env, .wrangler)")
        self.assertIn("(a, b, c and 2 more)", clean_files.private_reason(list("abcde")))


if __name__ == "__main__":
    unittest.main()
