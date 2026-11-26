"""Copies original media from the NAS, verifying size and SHA-256 before publishing the file."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Callable

CHUNK_BYTES = 8 * 1024 * 1024


class TransferError(RuntimeError):
    pass


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def copy_verified(
    source: Path,
    target: Path,
    *,
    size_bytes: int,
    sha256: str,
    progress: Callable[[int], None] | None = None,
    on_verify: Callable[[], None] | None = None,
) -> None:
    """Copy to a .partial file, check size and hash, then rename into place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    try:
        copied = 0
        with open(source, "rb") as src, open(partial, "wb") as dst:
            while chunk := src.read(CHUNK_BYTES):
                dst.write(chunk)
                copied += len(chunk)
                if progress:
                    progress(copied)
            dst.flush()
            os.fsync(dst.fileno())
        if copied != size_bytes:
            raise TransferError(f"{source.name}: copied {copied} bytes, expected {size_bytes}")
        if on_verify:
            on_verify()
        if sha256_of_file(partial) != sha256:
            raise TransferError(f"{source.name}: SHA-256 mismatch after copy")
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def free_space_bytes(path: Path) -> int:
    """Free space on the nearest existing ancestor, so a not-yet-created folder can be checked."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free
