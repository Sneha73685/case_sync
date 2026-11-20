"""
Filesystem helpers for the CaseSync ASR evaluation dataset intake:
restrictive permissions, durable syncing and owner-only file creation.

Recordings are voice data. Everything the intake creates is readable by the
owning user only: files 0600, directories 0700. Existing files and
directories are never re-permissioned.

Platform notes:
- Permission bits are honoured on POSIX filesystems (APFS, HFS+, ext4). FAT
  and exFAT ignore them.
- On macOS, fsync() does not force the drive to flush its cache, so
  F_FULLFSYNC is used where it is available. Directory syncing is best
  effort: some filesystems do not support it, and the intake then relies on
  the operating system's ordinary write-back.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

FILE_MODE = 0o600
DIR_MODE = 0o700


def sync_fd(fd: int) -> None:
    """Flush a file descriptor to stable storage as far as the platform allows."""
    full_sync = getattr(fcntl, "F_FULLFSYNC", None)
    if full_sync is not None:
        try:
            fcntl.fcntl(fd, full_sync)
            return
        except OSError:
            pass  # not supported for this descriptor or filesystem
    os.fsync(fd)


def sync_file(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        sync_fd(fd)
    finally:
        os.close(fd)


def sync_directory(path: Path) -> bool:
    """Flush a directory's entries (new names, renames). Best effort: returns
    False where the platform or filesystem does not support it."""
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return False
    try:
        sync_fd(fd)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def create_private_file(path: Path) -> int:
    """Create a new file readable and writable by the owner only and return
    its descriptor. Fails if anything already exists at `path`; a symbolic
    link there is not followed."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    return os.open(str(path), flags, FILE_MODE)


def make_private_directory(path: Path) -> bool:
    """Create one directory with owner-only access. Returns False, changing
    nothing, if it already exists."""
    try:
        os.mkdir(str(path), DIR_MODE)
    except FileExistsError:
        return False
    return True
