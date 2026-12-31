"""Strict, read-only change auditing for a task working directory."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path, PurePosixPath, PureWindowsPath

MAX_FILES = 500
MAX_BYTES = 100 * 1024 * 1024
_CHUNK_SIZE = 1024 * 1024
_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache"})
_SENSITIVE_DIRS = frozenset(
    {".git", ".ssh", ".aws", ".gnupg", ".kube", ".azure", ".dsh"}
)
_SENSITIVE_EXTENSIONS = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".ppk",
        ".gpg",
        ".asc",
        ".kdbx",
        ".env",
    }
)
_SENSITIVE_NAMES = frozenset(
    {
        ".env",
        ".envrc",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".git-credentials",
        ".htpasswd",
        ".pgpass",
        ".my.cnf",
        ".boto",
        ".s3cfg",
        ".dockercfg",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_ecdsa_sk",
        "id_ed25519_sk",
        "credentials",
        "credential",
        "secrets",
        "secret",
        "password",
        "passwd",
        "shadow",
        "token",
        "tokens",
        "auth",
        "apikey",
        "api_key",
        "access_key",
        "secret_key",
        "private_key",
    }
)
_DATA_EXTENSIONS = frozenset(
    {
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".txt",
        ".csv",
        ".xml",
        ".db",
        ".sqlite",
    }
)
_SENSITIVE_PATTERN = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"api[_-]?keys?|access[_-]?keys?|secret[_-]?keys?|"
    r"private[_-]?keys?|client[_-]?secrets?|auth[_-]?tokens?|"
    r"access[_-]?tokens?|refresh[_-]?tokens?|session[_-]?tokens?|"
    r"passw(?:or)?ds?|credentials?|secrets?|tokens?|apikeys?"
    r")(?:[^a-z0-9]|$)"
)
_WEAK_SENSITIVE_PATTERN = re.compile(
    r"(?:^|[^a-z0-9])(?:auth|cookies?|sessions?)(?:[^a-z0-9]|$)"
)


def _normalize_rel(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("relative path must be a string")
    if not value or "\x00" in value:
        raise ValueError("relative path is empty or contains NUL")
    text = value.replace("\\", "/")
    if text.startswith("/") or ":" in text or PureWindowsPath(text).drive:
        raise ValueError(f"path must be relative: {value!r}")
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"invalid relative path: {value!r}")
    return "/".join(parts)


def _is_sensitive_path(relative: str) -> bool:
    parts = relative.lower().split("/")
    if any(part in _SENSITIVE_DIRS for part in parts):
        return True
    base = parts[-1]
    if base == ".env" or base == ".envrc" or base.startswith(".env."):
        return True
    if base in _SENSITIVE_NAMES:
        return True
    suffix = PurePosixPath(base).suffix.lower()
    if suffix in _SENSITIVE_EXTENSIONS:
        return True
    if _SENSITIVE_PATTERN.search(base):
        return True
    return suffix in _DATA_EXTENSIONS and bool(
        _WEAK_SENSITIVE_PATTERN.search(base)
    )


def _is_link(path: str | os.PathLike[str]) -> bool:
    try:
        if os.path.islink(path):
            return True
        is_junction = getattr(os.path, "isjunction", None)
        return bool(is_junction is not None and is_junction(path))
    except OSError as exc:
        raise ValueError(f"cannot inspect path: {path}") from exc


def _validate_root(folder: Path) -> Path:
    try:
        root = Path(folder)
    except (TypeError, ValueError) as exc:
        raise ValueError("folder must be a path") from exc
    if _is_link(root):
        raise ValueError("folder must not be a symlink or junction")
    try:
        info = root.lstat()
    except OSError as exc:
        raise ValueError(f"folder is not accessible: {root}") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"folder is not a directory: {root}")
    return root


def _iter_files(root: Path) -> Iterator[tuple[Path, str, int]]:
    stack: list[tuple[Path, str, bool]] = [(root, "", False)]
    while stack:
        directory, rel_dir, ignored = stack.pop()
        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda entry: entry.name)
        except OSError as exc:
            raise ValueError(f"cannot list directory: {rel_dir or '.'}") from exc
        for entry in entries:
            rel = entry.name if not rel_dir else f"{rel_dir}/{entry.name}"
            if _is_sensitive_path(rel):
                raise ValueError(f"sensitive path is not allowed: {rel}")
            if _is_link(entry.path):
                raise ValueError(f"link path is not allowed: {rel}")
            try:
                info = os.lstat(entry.path)
            except OSError as exc:
                raise ValueError(f"cannot stat path: {rel}") from exc
            if stat.S_ISDIR(info.st_mode):
                is_cache = entry.name in _CACHE_DIRS
                stack.append((Path(entry.path), rel, ignored or is_cache))
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink > 1:
                    raise ValueError(f"hard link is not allowed: {rel}")
                if not ignored:
                    yield Path(entry.path), rel, info.st_size
            else:
                raise ValueError(f"unsupported file type: {rel}")


def _sha256(path: Path, relative: str, expected_size: int) -> str:
    digest = hashlib.sha256()
    read_size = 0
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise ValueError(f"invalid file or hard link: {relative}")
            while True:
                chunk = stream.read(_CHUNK_SIZE)
                if not chunk:
                    break
                read_size += len(chunk)
                if read_size > expected_size:
                    raise ValueError(
                        f"file changed while reading: {relative}"
                    )
                digest.update(chunk)
    except OSError as exc:
        raise ValueError(f"cannot read file: {relative}") from exc
    if read_size != expected_size:
        raise ValueError(f"file changed while reading: {relative}")
    return digest.hexdigest()


def snapshot(folder: Path) -> dict[str, str]:
    root = _validate_root(folder)
    result: dict[str, str] = {}
    total_bytes = 0
    file_count = 0
    for path, relative, size in _iter_files(root):
        file_count += 1
        if file_count > MAX_FILES:
            raise ValueError(f"file count exceeds limit: {MAX_FILES}")
        if size < 0 or total_bytes + size > MAX_BYTES:
            raise ValueError(f"total size exceeds limit: {MAX_BYTES} bytes")
        result[relative] = _sha256(path, relative, size)
        total_bytes += size
    return dict(sorted(result.items()))


def _normalize_baseline(baseline: dict[str, str]) -> dict[str, str]:
    if not isinstance(baseline, dict):
        raise ValueError("baseline must be a dict")
    normalized: dict[str, str] = {}
    for raw_path, digest in baseline.items():
        relative = _normalize_rel(raw_path)
        if relative in normalized:
            raise ValueError(f"duplicate baseline path: {relative}")
        if not isinstance(digest, str):
            raise ValueError(f"invalid baseline digest: {relative}")
        normalized[relative] = digest
    return normalized


def _normalize_outputs(outputs: list[str]) -> set[str]:
    if isinstance(outputs, (str, bytes)):
        raise ValueError("outputs must be a list of relative paths")
    try:
        items = list(outputs)
    except TypeError as exc:
        raise ValueError("outputs must be a list of relative paths") from exc
    return {_normalize_rel(item) for item in items}


def check_scope(
    folder: Path, baseline: dict[str, str], outputs: list[str]
) -> None:
    expected = _normalize_baseline(baseline)
    allowed = _normalize_outputs(outputs)
    current = snapshot(folder)
    changed = set(expected) ^ set(current)
    changed.update(
        key
        for key in expected.keys() & current.keys()
        if expected[key] != current[key]
    )
    violations = sorted(changed - allowed)
    if violations:
        shown = ", ".join(violations[:10])
        more = (
            f" (+{len(violations) - 10} more)"
            if len(violations) > 10
            else ""
        )
        raise ValueError(f"undeclared changes: {shown}{more}")
