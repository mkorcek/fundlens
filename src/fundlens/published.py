"""Download the published data file for the hosted app, and again when a new one is out."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 60


def download(url: str, folder: Path) -> Path:
    """The local copy of the file behind url; fetched only if it changed since the last time.

    The copy's name holds the file's ETag (the server's fingerprint of its content), so a new file
    never overwrites one that a visitor's query is reading. If the server cannot be reached, the
    last copy is used.
    """
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            version = response.headers.get("ETag") or response.headers.get("Last-Modified") or ""
            name = hashlib.sha256(f"{url} {version}".encode()).hexdigest()[:16]
            path = folder / f"{name}.duckdb"
            if version and path.exists():
                path.touch()  # the newest copy, also when the server went back to an older file
                return path  # leaving the "with" closes the connection before the file is sent
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as part:
                try:
                    shutil.copyfileobj(response, part, 1024 * 1024)  # 1 MB at a time
                    expected = response.headers.get("Content-Length")
                    if expected and part.tell() != int(expected):
                        raise OSError(f"got {part.tell():,} of {int(expected):,} bytes")
                except OSError:
                    os.unlink(part.name)
                    raise
            os.replace(part.name, path)
    except OSError as error:  # urllib's URLError and HTTPError are OSErrors too
        if copies := _copies(folder):
            log.warning("could not check %s (%s): using the last copy", url, error)
            return copies[0]
        raise
    for old in _copies(folder)[1:]:
        old.unlink()  # Linux keeps the data for queries that still have the file open
    log.info("downloaded %s (%.0f MB)", url, path.stat().st_size / 1e6)
    return path


def _copies(folder: Path) -> list[Path]:
    """The downloaded files, newest first."""
    return sorted(folder.glob("*.duckdb"), key=lambda p: p.stat().st_mtime, reverse=True)
