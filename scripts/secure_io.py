#!/usr/bin/env python3
"""Race-resistant file access rooted at a verified directory."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

_REPARSE_ATTRIBUTE = 0x400
IO_REPARSE_TAG_SYMLINK = 0xA000000C
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
_IO_REPARSE_TAG_CLOUD_BASE = 0x9000001A
_IO_REPARSE_TAG_CLOUD_MASK = ~0x0000F000
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_PLACEHOLDER_ATTR_MASK = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)


def is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_ATTRIBUTE)


def is_cloud_reparse_tag(tag: int) -> bool:
    """Return True for Windows Cloud Files API reparse tags (IO_REPARSE_TAG_CLOUD..CLOUD_F)."""
    return bool(tag) and (tag & _IO_REPARSE_TAG_CLOUD_MASK) == _IO_REPARSE_TAG_CLOUD_BASE


def is_cloud_placeholder(info: os.stat_result) -> bool:
    """Return True if Windows stat attributes indicate an unhydrated cloud placeholder."""
    return bool(getattr(info, "st_file_attributes", 0) & CLOUD_PLACEHOLDER_ATTR_MASK)


def is_unsafe_link_or_reparse(info: os.stat_result) -> bool:
    """Return True for symlinks, junctions/mount points, or unknown/non-cloud reparse points."""
    reparse_tag = int(getattr(info, "st_reparse_tag", 0) or 0)
    if stat.S_ISLNK(info.st_mode) or reparse_tag in (
        IO_REPARSE_TAG_SYMLINK,
        IO_REPARSE_TAG_MOUNT_POINT,
    ):
        return True
    if not is_reparse(info):
        return False
    if (
        stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
    ) and is_cloud_reparse_tag(reparse_tag):
        return False
    if stat.S_ISREG(info.st_mode) and is_cloud_placeholder(info):
        return False
    return True


def is_link_or_reparse(path: Path) -> bool:
    """Return True if path is a symlink or reparse point (returns False if missing)."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or is_reparse(info)


def write_all(descriptor: int, payload: bytes) -> None:
    """Write all bytes to an OS file descriptor, handling partial writes safely."""
    view = memoryview(payload)
    offset = 0
    while offset < len(view):
        written = os.write(descriptor, view[offset:])
        if written <= 0:
            raise OSError(f"Short write: wrote {offset} of {len(view)} bytes")
        offset += written


def canonical_json_sha256(payload: Any, *, compact: bool = False) -> str:
    """Return deterministic SHA-256 hex digest of canonical JSON payload."""
    if compact:
        raw = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    else:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def ensure_directory_tree(base: Path, target: Path) -> Path:
    """Explicit provisioning only: create a bounded chain, refusing linked components."""
    base = base.expanduser().resolve(strict=True)
    target = target.expanduser().absolute()
    try:
        relative = target.relative_to(base)
    except ValueError:
        raise ValueError(f"Directory target must stay below its trusted base: {target}") from None
    with ExitStack() as pins:
        pins.enter_context(SecureParent(base, ".provision-anchor", allow_hidden=True))
        current = base
        for part in relative.parts:
            if part in {"", ".", ".."}:
                raise ValueError(f"Unsafe directory component: {part}")
            candidate = current / part
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                try:
                    candidate.mkdir()
                except FileExistsError:
                    pass
                info = candidate.lstat()
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or is_reparse(info):
                raise ValueError(f"Directories cannot be links or reparse points: {candidate}")
            relative_anchor = (candidate.relative_to(base) / ".provision-anchor").as_posix()
            pins.enter_context(SecureParent(base, relative_anchor, allow_hidden=True))
            current = candidate
    return target


def validate_relative_path(relative_path: str, *, allow_hidden: bool = False) -> PurePosixPath:
    if "\\" in relative_path:
        raise ValueError(f"Backslashes are not allowed in vault-relative paths: {relative_path}")
    relative = PurePosixPath(relative_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in {"", ".", ".."} for part in relative.parts)
        or any(
            (part.startswith(".") and not allow_hidden) or ":" in part for part in relative.parts
        )
    ):
        raise ValueError(f"Unsafe relative path: {relative_path}")
    return relative


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _DELETE = 0x00010000
    _FILE_READ_ATTRIBUTES = 0x80
    _FILE_LIST_DIRECTORY = 0x1
    _FILE_SHARE_READ = 0x1
    _FILE_SHARE_WRITE = 0x2
    _CREATE_NEW = 1
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_DIRECTORY = 0x10
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_ = [
            ("file_attributes", wintypes.DWORD),
            ("creation_time", wintypes.FILETIME),
            ("last_access_time", wintypes.FILETIME),
            ("last_write_time", wintypes.FILETIME),
            ("volume_serial_number", wintypes.DWORD),
            ("file_size_high", wintypes.DWORD),
            ("file_size_low", wintypes.DWORD),
            ("number_of_links", wintypes.DWORD),
            ("file_index_high", wintypes.DWORD),
            ("file_index_low", wintypes.DWORD),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_file = _kernel32.CreateFileW
    _create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _create_file.restype = wintypes.HANDLE
    _close_handle = _kernel32.CloseHandle
    _close_handle.argtypes = (wintypes.HANDLE,)
    _close_handle.restype = wintypes.BOOL
    _get_final_path = _kernel32.GetFinalPathNameByHandleW
    _get_final_path.argtypes = (
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    _get_final_path.restype = wintypes.DWORD
    _get_information = _kernel32.GetFileInformationByHandle
    _get_information.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_ByHandleFileInformation),
    )
    _get_information.restype = wintypes.BOOL


def _normalized_windows_path(value: str) -> str:
    if value.startswith("\\\\?\\UNC\\"):
        value = "\\\\" + value[8:]
    elif value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(os.path.abspath(value))


def _windows_final_path(handle: Any) -> str:
    size = 512
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        written = _get_final_path(handle, buffer, size, 0)
        if written == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        if written < size:
            return _normalized_windows_path(buffer.value)
        size = written + 1


def _windows_information(handle: Any) -> Any:
    information = _ByHandleFileInformation()
    if not _get_information(handle, ctypes.byref(information)):
        raise ctypes.WinError(ctypes.get_last_error())
    return information


def _retry_seconds(retry_seconds: float | None = None) -> float:
    if retry_seconds is not None:
        return retry_seconds
    return float(
        os.environ.get(
            "KNOWLEDGE_ROUTER_IO_RETRY_SECONDS",
            "1.5" if os.name == "nt" else "0.0",
        )
    )


def _windows_open_raw(
    path: Path,
    *,
    access: int,
    share: int,
    disposition: int,
    directory: bool,
    retry_seconds: float = 0.0,
    allow_hardlinks: bool = False,
    expected_final_path: str | None = None,
) -> Any:
    flags = _FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= _FILE_FLAG_BACKUP_SEMANTICS
    deadline = time.monotonic() + retry_seconds
    while True:
        handle = _create_file(str(path), access, share, None, disposition, flags, None)
        if handle != _INVALID_HANDLE_VALUE:
            # Cloud sync services (e.g. Google Drive / OneDrive) on Windows may temporarily
            # hard-link files during upload/snapshot staging. If time remains, retry.
            if (
                not directory
                and disposition == _OPEN_EXISTING
                and not allow_hardlinks
                and time.monotonic() < deadline
            ):
                try:
                    info = _windows_information(handle)
                except Exception:
                    _close_handle(handle)
                    raise
                if info.number_of_links > 1:
                    _close_handle(handle)
                    time.sleep(0.05)
                    continue
            break
        error = ctypes.get_last_error()
        if error not in {32, 33} or time.monotonic() >= deadline:
            raise ctypes.WinError(error)
        time.sleep(0.01)
    try:
        information = _windows_information(handle)
        if information.file_attributes & _REPARSE_ATTRIBUTE:
            raise ValueError(f"Symlink/reparse points are not allowed: {path}")
        is_directory = bool(information.file_attributes & _FILE_ATTRIBUTE_DIRECTORY)
        if is_directory != directory:
            raise ValueError(f"Unexpected filesystem object type: {path}")
        expected = (
            expected_final_path
            if expected_final_path is not None
            else _normalized_windows_path(str(path.resolve()))
        )
        if _windows_final_path(handle) != expected:
            raise RuntimeError(f"Filesystem object changed while opening: {path}")
        if not directory and information.number_of_links > 1 and not allow_hardlinks:
            raise ValueError(f"Hard-linked targets are not allowed: {path}")
        return handle
    except Exception:
        _close_handle(handle)
        raise


def _validate_sibling_name(target_name: str) -> None:
    if (
        not target_name
        or "\\" in target_name
        or "/" in target_name
        or ":" in target_name
        or PurePosixPath(target_name).name != target_name
        or target_name in {"", ".", ".."}
    ):
        raise ValueError(f"Unsafe sibling filename: {target_name}")


class SecureParent(AbstractContextManager["SecureParent"]):
    """Pin every parent component and open the final file relative to that chain."""

    def __init__(self, root: Path, relative_path: str, *, allow_hidden: bool = False) -> None:
        self.root = root.expanduser().resolve(strict=True)
        self.relative = validate_relative_path(relative_path, allow_hidden=allow_hidden)
        self.parent = self.root.joinpath(*self.relative.parts[:-1])
        self.path = self.parent / self.relative.name
        self._handles: list[Any] = []
        self._fds: list[int] = []
        self._parent_final_path: str | None = None

    def __enter__(self) -> SecureParent:
        if not self.root.is_dir():
            raise FileNotFoundError(f"Root directory does not exist: {self.root}")
        try:
            if os.name == "nt":
                root_expected = _normalized_windows_path(str(self.root))
                root_handle = _windows_open_raw(
                    self.root,
                    # Denying DELETE sharing pins the directory. Requesting
                    # DELETE access ourselves is unnecessary and conflicts
                    # with ordinary readers that also deny DELETE sharing.
                    # Attribute-only opens do not enforce this sharing lock;
                    # LIST_DIRECTORY is required to retain rename protection.
                    access=_FILE_READ_ATTRIBUTES | _FILE_LIST_DIRECTORY,
                    share=_FILE_SHARE_READ | _FILE_SHARE_WRITE,
                    disposition=_OPEN_EXISTING,
                    directory=True,
                    retry_seconds=30.0,
                    expected_final_path=root_expected,
                )
                self._handles.append(root_handle)
                current = self.root
                current_final = root_expected
                for part in self.relative.parts[:-1]:
                    current /= part
                    expected_dir = _normalized_windows_path(os.path.join(current_final, part))
                    handle = _windows_open_raw(
                        current,
                        access=_FILE_READ_ATTRIBUTES | _FILE_LIST_DIRECTORY,
                        share=_FILE_SHARE_READ | _FILE_SHARE_WRITE,
                        disposition=_OPEN_EXISTING,
                        directory=True,
                        retry_seconds=30.0,
                        expected_final_path=expected_dir,
                    )
                    self._handles.append(handle)
                    current_final = expected_dir
                self._parent_final_path = current_final
            else:
                flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(self.root, flags)
                self._fds.append(descriptor)
                for part in self.relative.parts[:-1]:
                    descriptor = os.open(part, flags, dir_fd=descriptor)
                    self._fds.append(descriptor)
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        for descriptor in reversed(self._fds):
            os.close(descriptor)
        self._fds.clear()
        if os.name == "nt":
            for handle in reversed(self._handles):
                _close_handle(handle)
        self._handles.clear()
        self._parent_final_path = None

    def _validate_descriptor(
        self, descriptor: int, path: Path, *, allow_hardlinks: bool = False
    ) -> None:
        information = os.fstat(descriptor)
        if not stat.S_ISREG(information.st_mode) or is_reparse(information):
            raise ValueError(f"Capture target is not a regular file: {path}")
        if information.st_nlink > 1 and not allow_hardlinks:
            raise ValueError(f"Hard-linked targets are not allowed: {path}")

    def _expected_sibling_final_path(self, target_name: str) -> str | None:
        if self._parent_final_path is None:
            return None
        return _normalized_windows_path(os.path.join(self._parent_final_path, target_name))

    def open_existing(
        self,
        *,
        writable: bool,
        exclusive_writes: bool = True,
        exclusive_readers: bool = False,
        name: str | None = None,
        allow_hardlinks: bool = False,
        retry_seconds: float | None = None,
    ) -> int:
        if not self._handles and not self._fds:
            raise RuntimeError("SecureParent must be entered before opening files")
        if writable and allow_hardlinks:
            raise ValueError("Hardlink permission is restricted to read-only source handles")
        target_name = name or self.relative.name
        _validate_sibling_name(target_name)
        target_path = self.parent / target_name
        effective_retry = _retry_seconds(retry_seconds)
        if os.name == "nt":
            access = _GENERIC_READ | (_GENERIC_WRITE if writable else 0)
            share = (
                _FILE_SHARE_READ
                if writable and exclusive_writes
                else _FILE_SHARE_READ | _FILE_SHARE_WRITE
            )
            if exclusive_readers:
                share = 0
            handle = _windows_open_raw(
                target_path,
                access=access,
                share=share,
                disposition=_OPEN_EXISTING,
                directory=False,
                retry_seconds=effective_retry,
                allow_hardlinks=allow_hardlinks,
                expected_final_path=self._expected_sibling_final_path(target_name),
            )
            flags = os.O_RDWR if writable else os.O_RDONLY
            flags |= getattr(os, "O_BINARY", 0)
            try:
                descriptor = msvcrt.open_osfhandle(int(handle), flags)
            except Exception:
                _close_handle(handle)
                raise
        else:
            if (writable and exclusive_writes) or exclusive_readers:
                raise RuntimeError(
                    "Atomic append capture currently requires Windows exclusive file sharing"
                )
            flags = (os.O_RDWR if writable else os.O_RDONLY) | getattr(os, "O_CLOEXEC", 0)
            flags |= getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(target_name, flags, dir_fd=self._fds[-1])
        try:
            self._validate_descriptor(descriptor, target_path, allow_hardlinks=allow_hardlinks)
        except Exception:
            os.close(descriptor)
            raise
        return descriptor

    def create_new(
        self,
        *,
        mode: int = 0o600,
        name: str | None = None,
        retry_seconds: float | None = None,
    ) -> int:
        if not self._handles and not self._fds:
            raise RuntimeError("SecureParent must be entered before creating files")
        target_name = name or self.relative.name
        _validate_sibling_name(target_name)
        target_path = self.parent / target_name
        effective_retry = _retry_seconds(retry_seconds)
        if os.name == "nt":
            handle = _windows_open_raw(
                target_path,
                access=_GENERIC_READ | _GENERIC_WRITE,
                share=_FILE_SHARE_READ,
                disposition=_CREATE_NEW,
                directory=False,
                retry_seconds=effective_retry,
                expected_final_path=self._expected_sibling_final_path(target_name),
            )
            flags = os.O_RDWR | getattr(os, "O_BINARY", 0)
            try:
                descriptor = msvcrt.open_osfhandle(int(handle), flags)
            except Exception:
                _close_handle(handle)
                raise
        else:
            flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(target_name, flags, mode, dir_fd=self._fds[-1])
        try:
            self._validate_descriptor(descriptor, target_path)
        except Exception:
            os.close(descriptor)
            raise
        return descriptor

    def open_sibling_read(
        self,
        name: str,
        *,
        allow_hardlinks: bool = True,
        retry_seconds: float | None = None,
    ) -> int:
        """Open a validated read-only sibling file descriptor under this live directory guard."""
        if not self._handles and not self._fds:
            raise RuntimeError("Reading requires an active directory guard")
        return self.open_existing(
            writable=False,
            name=name,
            allow_hardlinks=allow_hardlinks,
            retry_seconds=retry_seconds,
        )

    def read_bytes(
        self,
        *,
        name: str | None = None,
        allow_hardlinks: bool = False,
        retry_seconds: float | None = None,
    ) -> bytes:
        """Read one validated sibling while reusing this live parent guard."""
        if not self._handles and not self._fds:
            raise RuntimeError("Reading requires an active directory guard")
        descriptor = self.open_existing(
            writable=False,
            name=name,
            allow_hardlinks=allow_hardlinks,
            retry_seconds=retry_seconds,
        )
        try:
            chunks: list[bytes] = []
            while chunk := os.read(descriptor, 1024 * 1024):
                chunks.append(chunk)
            return chunks[0] if len(chunks) == 1 else b"".join(chunks)
        finally:
            os.close(descriptor)

    def read_sibling_bytes(
        self,
        name: str,
        *,
        allow_hardlinks: bool = True,
        retry_seconds: float | None = None,
    ) -> bytes:
        """Read all bytes of one validated sibling file under this live directory guard."""
        return self.read_bytes(
            name=name,
            allow_hardlinks=allow_hardlinks,
            retry_seconds=retry_seconds,
        )

    def peek_and_read_sibling(
        self,
        name: str,
        *,
        peek_bytes: int = 2048,
        predicate: Callable[[bytes], bool],
        allow_hardlinks: bool = True,
        retry_seconds: float | None = None,
    ) -> bytes | None:
        """Read up to `peek_bytes` of a sibling; close immediately if `predicate(head)` is False."""
        if peek_bytes < 1:
            raise ValueError("peek_bytes must be a positive integer")
        descriptor = self.open_sibling_read(
            name,
            allow_hardlinks=allow_hardlinks,
            retry_seconds=retry_seconds,
        )
        try:
            head_chunks: list[bytes] = []
            head_len = 0
            eof = False
            while head_len < peek_bytes:
                chunk = os.read(descriptor, peek_bytes - head_len)
                if not chunk:
                    eof = True
                    break
                head_chunks.append(chunk)
                head_len += len(chunk)
            head = head_chunks[0] if len(head_chunks) == 1 else b"".join(head_chunks)
            if not predicate(head):
                return None
            if eof:
                return head
            chunks = [head]
            while chunk := os.read(descriptor, 1024 * 1024):
                chunks.append(chunk)
            return chunks[0] if len(chunks) == 1 else b"".join(chunks)
        finally:
            os.close(descriptor)


def secure_read_bytes(root: Path, relative_path: str) -> bytes:
    with SecureParent(root, relative_path) as parent:
        return parent.read_bytes()


def secure_read_source_bytes(root: Path, relative_path: str) -> bytes:
    """Read an explicitly registered source; hardlinks do not redirect its rooted path.

    Symlinks/reparse points, traversal and non-regular files remain refused.
    Control records and mutation planning must use the strict reader above.
    """
    with SecureParent(root, relative_path) as parent:
        return parent.read_bytes(allow_hardlinks=True)
