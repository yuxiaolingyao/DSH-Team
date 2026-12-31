"""Unit tests for the strict task-folder policy module."""

from __future__ import annotations

import hashlib
import os
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

import policy


def _new_temp_dir() -> Path:
    base = Path(__file__).resolve().parent
    while True:
        path = base / f".policy_test_{uuid.uuid4().hex[:12]}"
        try:
            path.mkdir()
        except FileExistsError:
            continue
        return path


def _write(root: Path, relative: str, data: bytes = b"") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _remove_link(path: Path) -> None:
    try:
        is_link = os.path.islink(path)
        is_junction = getattr(os.path, "isjunction", lambda _: False)(path)
        if not (is_link or is_junction):
            return
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    except FileNotFoundError:
        return


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = _new_temp_dir()
        self.addCleanup(shutil.rmtree, self.root)

    def _make_symlink(self, link: Path, target: Path, is_dir: bool = False) -> bool:
        try:
            os.symlink(target, link, target_is_directory=is_dir)
        except (OSError, NotImplementedError):
            return False
        self.addCleanup(_remove_link, link)
        return True

    def _make_junction(self, link: Path, target: Path) -> bool:
        if os.name != "nt":
            return False
        try:
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, OSError, AttributeError):
            return False
        self.addCleanup(_remove_link, link)
        return True

    def test_default_limits_match_policy(self) -> None:
        self.assertEqual(policy.MAX_FILES, 500)
        self.assertEqual(policy.MAX_BYTES, 100 * 1024 * 1024)

    def test_snapshot_hashes_files_with_posix_keys(self) -> None:
        data_a = "alpha\n".encode("utf-8")
        data_b = "中文内容".encode("utf-8")
        _write(self.root, "a.txt", data_a)
        _write(self.root, "sub/b.bin", data_b)
        _write(self.root, "empty.txt")
        result = policy.snapshot(self.root)
        expected = {
            "a.txt": hashlib.sha256(data_a).hexdigest(),
            "empty.txt": hashlib.sha256(b"").hexdigest(),
            "sub/b.bin": hashlib.sha256(data_b).hexdigest(),
        }
        self.assertEqual(result, expected)
        self.assertTrue(all("\\" not in key for key in result))

    def test_snapshot_hashes_across_stream_chunks(self) -> None:
        data = b"abcdefghijklmnopqrstuvwxyz"
        _write(self.root, "chunks.bin", data)
        with mock.patch.object(policy, "_CHUNK_SIZE", 4):
            result = policy.snapshot(self.root)
        self.assertEqual(
            result["chunks.bin"], hashlib.sha256(data).hexdigest()
        )

    def test_snapshot_rejects_missing_or_non_directory_folder(self) -> None:
        with self.assertRaises(ValueError):
            policy.snapshot(self.root / "missing")
        file_path = _write(self.root, "a.txt", b"a")
        with self.assertRaises(ValueError):
            policy.snapshot(file_path)

    def test_snapshot_ignores_ordinary_cache_directories(self) -> None:
        _write(self.root, "keep.txt", b"k")
        _write(self.root, "__pycache__/x.pyc", b"x")
        _write(self.root, "sub/__pycache__/y.pyc", b"y")
        _write(self.root, ".pytest_cache/v/cache/README.md", b"cache")
        self.assertEqual(set(policy.snapshot(self.root)), {"keep.txt"})
        with mock.patch.object(policy, "MAX_FILES", 1):
            self.assertEqual(set(policy.snapshot(self.root)), {"keep.txt"})

    def test_check_scope_accepts_declared_changes(self) -> None:
        _write(self.root, "keep.txt", b"before")
        _write(self.root, "old.txt", b"old")
        baseline = policy.snapshot(self.root)
        _write(self.root, "out.txt", b"new")
        _write(self.root, "keep.txt", b"after")
        (self.root / "old.txt").unlink()
        policy.check_scope(
            self.root, baseline, ["out.txt", "keep.txt", "old.txt"]
        )

    def test_check_scope_rejects_undeclared_addition(self) -> None:
        _write(self.root, "keep.txt", b"k")
        baseline = policy.snapshot(self.root)
        _write(self.root, "extra.txt", b"x")
        with self.assertRaises(ValueError):
            policy.check_scope(self.root, baseline, ["out.txt"])

    def test_check_scope_rejects_undeclared_modification(self) -> None:
        _write(self.root, "keep.txt", b"before")
        baseline = policy.snapshot(self.root)
        _write(self.root, "keep.txt", b"after")
        with self.assertRaises(ValueError):
            policy.check_scope(self.root, baseline, ["out.txt"])

    def test_check_scope_rejects_undeclared_deletion(self) -> None:
        _write(self.root, "keep.txt", b"k")
        baseline = policy.snapshot(self.root)
        (self.root / "keep.txt").unlink()
        with self.assertRaises(ValueError):
            policy.check_scope(self.root, baseline, ["out.txt"])

    def test_check_scope_rejects_invalid_output_paths(self) -> None:
        baseline = policy.snapshot(self.root)
        bad_outputs = ["../x", "/x", "a/../b", "a//b", "", "C:/x"]
        for output in bad_outputs:
            with self.subTest(output=output):
                with self.assertRaises(ValueError):
                    policy.check_scope(self.root, baseline, [output])

    def test_snapshot_rejects_symlink_file(self) -> None:
        target = _write(self.root, "target.txt", b"target")
        link = self.root / "link.txt"
        if not self._make_symlink(link, target):
            self.skipTest("symlink creation is not permitted")
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)

    def test_snapshot_rejects_symlink_directory(self) -> None:
        target = self.root / "real"
        target.mkdir()
        _write(target, "a.txt", b"a")
        link = self.root / "linked"
        if not self._make_symlink(link, target, is_dir=True):
            self.skipTest("symlink creation is not permitted")
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)

    def test_snapshot_rejects_junction(self) -> None:
        target = self.root / "real"
        target.mkdir()
        _write(target, "a.txt", b"a")
        link = self.root / "junction"
        if not self._make_junction(link, target):
            self.skipTest("junction creation is not available")
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)

    def test_snapshot_rejects_hard_link(self) -> None:
        original = _write(self.root, "original.txt", b"same")
        alias = self.root / "alias.txt"
        try:
            os.link(original, alias)
        except OSError:
            self.skipTest("hard link creation is not available")
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)

    def test_snapshot_rejects_sensitive_paths(self) -> None:
        cases = [
            ".env",
            "id_rsa",
            "credentials.json",
            "server.pem",
            ".npmrc",
            ".ssh/config",
            "auth.json",
        ]
        for index, relative in enumerate(cases):
            case_root = self.root / f"case_{index}"
            _write(case_root, relative, b"placeholder")
            with self.subTest(relative=relative):
                with self.assertRaises(ValueError):
                    policy.snapshot(case_root)

    def test_snapshot_enforces_default_file_count_limit(self) -> None:
        for index in range(policy.MAX_FILES):
            _write(self.root, f"f{index:04d}.txt")
        self.assertEqual(len(policy.snapshot(self.root)), policy.MAX_FILES)
        _write(self.root, "overflow.txt")
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)

    def test_snapshot_accepts_file_count_at_limit(self) -> None:
        with mock.patch.object(policy, "MAX_FILES", 3):
            for index in range(3):
                _write(self.root, f"f{index}.txt")
            self.assertEqual(len(policy.snapshot(self.root)), 3)
            _write(self.root, "f3.txt")
            with self.assertRaises(ValueError):
                policy.snapshot(self.root)

    def test_snapshot_enforces_total_size_limit(self) -> None:
        with mock.patch.object(policy, "MAX_BYTES", 10):
            _write(self.root, "a.bin", b"12345")
            _write(self.root, "b.bin", b"67890")
            self.assertEqual(len(policy.snapshot(self.root)), 2)
            _write(self.root, "c.bin", b"x")
            with self.assertRaises(ValueError):
                policy.snapshot(self.root)

    def test_snapshot_rejects_default_size_over_limit(self) -> None:
        big = self.root / "big.bin"
        with big.open("wb") as handle:
            handle.truncate(policy.MAX_BYTES + 1)
        with self.assertRaises(ValueError):
            policy.snapshot(self.root)


if __name__ == "__main__":
    unittest.main()
