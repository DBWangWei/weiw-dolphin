"""A narrow, text-only exchange with one user-selected host directory.

The guest gets neither a filesystem mount nor a host path. Opening a folder pins
its identity. Every operation checks that identity and the current exclusions.
"""

import hashlib
import os
import re
import secrets
import stat
import tempfile
import threading
import unicodedata
from contextlib import ExitStack, contextmanager
from functools import wraps
from pathlib import Path

from errors import ReaderError

TEXT_EXTENSIONS = (
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".tex",
    ".yaml",
    ".yml",
    ".html",
    ".htm",
    ".srt",
    ".vtt",
    ".log",
)
MAX_BYTES = 64 * 1024
_MAX_ENTRIES = 200
_WRITE_LOCK = threading.Lock()
_INVALID = "请使用共享文件夹内的相对路径，不能使用隐藏文件、设备名或链接。"
_UNSAFE = "请选择专用的本地共享文件夹，不能选择主目录、系统目录或整个临时目录。"
_CHANGED = "共享文件夹已变化，请在设置中重新选择。"
_CONFLICT = (
    "共享文件已经存在、已改变或已移除。请先读取最新版本，使用其 sha256 确认覆盖。"
)
_TEXT = "共享文件必须为不超过 64 KiB 的 UTF-8 文本。"
_WIN = os.name == "nt"


def _checked(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except FileNotFoundError:
            raise ReaderError("找不到共享文件或文件夹。请核对名称和设置。") from None
        except (OSError, TypeError, ValueError, RuntimeError, OverflowError):
            raise ReaderError(
                "无法访问共享文件，请检查路径、权限和磁盘空间。"
            ) from None

    return call


@_checked
def default_folder(*, legacy=False):
    root = Path(tempfile.gettempdir()).resolve(strict=True)
    name = "WeiW Reader Shared" if legacy else "WeiW-Reader_Shared"
    if not _WIN and root.stat().st_mode & 0o022:
        name += "-" + str(os.getuid())
    return root / name


def _component(name):
    # Reject NT devices, short-name aliases, alternate data streams and path
    # separators on all platforms so the same request is portable.
    if (
        not name
        or name.startswith(".")
        or name.endswith((" ", "."))
        or len(name.encode()) > 255
        or re.search(r'[<>:"/\\|?*~\x00-\x1f\x7f]', name)
        or re.fullmatch(
            r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|(?:lpt|com)[0-9¹²³])",
            name.partition(".")[0].rstrip(),
        )
    ):
        raise ReaderError(_INVALID)


def _parts(path, *, folder=False):
    if not isinstance(path, str) or len(path) > 1024:
        raise ReaderError(_INVALID)
    if folder and not path:
        return []
    parts = path.split("/")
    if len(parts) > 16:
        raise ReaderError(_INVALID)
    for name in parts:
        _component(name)
    if not folder:
        _document(parts[-1])
    return parts


def _document(name):
    name = name.casefold()
    if (
        not name.endswith(TEXT_EXTENSIONS)
        or name.endswith(".weiw.json")
        or name.partition(".")[0]
        in {
            "auth",
            "credentials",
            "token",
            "tokens",
            "secret",
            "secrets",
            "password",
            "passwords",
        }
    ):
        raise ReaderError("不支持此共享文件。请使用 Markdown、TXT 等普通文本文件。")


def _key(path):
    # macOS can expose aliases differing in case or Unicode normalization.
    return tuple(unicodedata.normalize("NFC", p).casefold() for p in path.parts)


def _identity(st):
    if not st.st_ino:
        raise ReaderError(_UNSAFE)
    return f"{st.st_dev}:{st.st_ino}:{getattr(st, 'st_birthtime', 0)}"


def _check(st, *, folder):
    forbidden = (
        stat.FILE_ATTRIBUTE_REPARSE_POINT
        | stat.FILE_ATTRIBUTE_HIDDEN
        | stat.FILE_ATTRIBUTE_SYSTEM
    )
    if getattr(st, "st_file_attributes", 0) & forbidden:
        raise ReaderError(_INVALID)
    if folder:
        if not stat.S_ISDIR(st.st_mode):
            raise ReaderError(_INVALID)
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ReaderError(_INVALID)


@contextmanager
def _pin_windows(path):
    # No FILE_SHARE_DELETE. Keep every traversed directory in place until
    # the operation completes, including the final replace. Never follow a
    # junction to acquire this handle.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0, 3, None, 3, 0x02000000 | 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


class SharedFolder:
    @_checked
    def __init__(self, path, protected=()):
        path = Path(path)
        if (
            not path.is_absolute()
            or ".." in path.parts
            or (_WIN and path.drive.startswith("\\"))
        ):
            raise ReaderError(_UNSAFE)
        default = default_folder()
        if path == default:
            path.mkdir(mode=0o700, exist_ok=True)
        st = path.lstat()
        _check(st, folder=True)
        self.path = path.resolve(strict=True)
        self.identity = _identity(st)
        self._protected = protected if callable(protected) else tuple(protected)
        if (
            self.path == default
            and not _WIN
            and (st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077)
        ):
            raise ReaderError("默认共享文件夹权限不安全，请选择其他专用文件夹。")
        roots = [Path.home().resolve(), default.parent]
        if _WIN:
            roots.extend(
                Path(os.environ[k]).resolve()
                for k in (
                    "SYSTEMROOT",
                    "ProgramFiles",
                    "ProgramData",
                    "APPDATA",
                    "LOCALAPPDATA",
                )
                if k in os.environ
            )
        else:
            roots.extend(
                Path(p).resolve()
                for p in ("/etc", "/usr", "/bin", "/System", "/Library", "/tmp")
            )
        if (
            not self.path.name
            or any(p.startswith(".") for p in self.path.parts)
            or any(self.path == root or self.path in root.parents for root in roots)
        ):
            raise ReaderError(_UNSAFE)
        self._guard(self.path, self._exclusions())

    def _exclusions(self):
        paths = self._protected() if callable(self._protected) else self._protected
        return {_key(Path(p).resolve()) for p in paths}

    @staticmethod
    def _guard(path, excluded):
        key = _key(path)
        if any(key[: len(p)] == p for p in excluded):
            raise ReaderError("工作台文件、已打开文档和批注受保护。请换用其他名称。")

    @contextmanager
    def _directory(self, parts):
        excluded = self._exclusions()
        with ExitStack() as stack:
            path, fd = self.path, None
            for part in [None, *parts]:
                if part is not None:
                    path = path / part
                self._guard(path, excluded)
                if _WIN:
                    stack.enter_context(_pin_windows(path))
                    st = path.lstat()
                    if path.resolve(strict=True) != path:
                        raise ReaderError(_CHANGED)
                else:
                    fd = os.open(
                        part or path,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=fd,
                    )
                    stack.callback(os.close, fd)
                    st = os.fstat(fd)
                _check(st, folder=True)
                if part is None and _identity(st) != self.identity:
                    raise ReaderError(_CHANGED)
            yield path, fd, excluded

    @_checked
    def list(self, path=""):
        entries = []
        truncated = False
        with self._directory(_parts(path, folder=True)) as (directory, fd, excluded):
            with os.scandir(directory if _WIN else fd) as stream:
                for n, entry in enumerate(stream):
                    if n >= 2000 or len(entries) >= _MAX_ENTRIES:
                        truncated = True
                        break
                    try:
                        _component(entry.name)
                        self._guard(directory / entry.name, excluded)
                        # Windows DirEntry.stat() reports a zero link count.
                        st = (
                            Path(entry.path).lstat()
                            if _WIN
                            else entry.stat(follow_symlinks=False)
                        )
                        folder = stat.S_ISDIR(st.st_mode)
                        _check(st, folder=folder)
                        if folder:
                            entries.append(dict(name=entry.name, type="directory"))
                        else:
                            _document(entry.name)
                            entries.append(
                                dict(name=entry.name, type="file", bytes=st.st_size)
                            )
                    except (OSError, ReaderError, UnicodeError):
                        continue
        entries.sort(key=lambda e: e["name"].casefold())
        return dict(path=path, entries=entries, truncated=truncated)

    @staticmethod
    def _read(name, fd):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        _check(st, folder=False)
        if st.st_size > MAX_BYTES:
            raise ReaderError(_TEXT)
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as src:
            info = os.fstat(src.fileno())
            _check(info, folder=False)
            if not os.path.samestat(st, info):
                raise ReaderError(_CONFLICT)
            raw = src.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or b"\0" in raw:
            raise ReaderError(_TEXT)
        try:
            text = raw.decode("utf-8")
        except UnicodeError:
            raise ReaderError(_TEXT) from None
        return dict(text=text, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())

    @_checked
    def read(self, path):
        *parent, name = _parts(path)
        with self._directory(parent) as (directory, fd, excluded):
            self._guard(directory / name, excluded)
            return dict(path=path, **self._read(directory / name if _WIN else name, fd))

    @_checked
    def write(self, path, text, expected=None):
        *parent, name = _parts(path)
        if not isinstance(text, str) or "\0" in text or len(text) > MAX_BYTES:
            raise ReaderError(_TEXT)
        raw = text.encode()
        if len(raw) > MAX_BYTES:
            raise ReaderError(_TEXT)
        if expected is not None and (
            not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected)
        ):
            raise ReaderError(_CONFLICT)
        with self._directory(parent) as (directory, fd, excluded), _WRITE_LOCK:
            self._guard(directory / name, excluded)
            target = directory / name if _WIN else name
            tmp = ".weiw-" + secrets.token_hex(16)
            if _WIN:
                tmp = directory / tmp
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
            out = os.open(tmp, flags, 0o600, dir_fd=fd)
            try:
                with os.fdopen(out, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                if expected is not None:
                    if self._read(target, fd)["sha256"] != expected:
                        raise ReaderError(_CONFLICT)
                    os.replace(tmp, target, src_dir_fd=fd, dst_dir_fd=fd)
                elif _WIN:
                    # Windows rename fails if the destination already exists.
                    os.rename(tmp, target)
                else:
                    os.link(
                        tmp, target, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False
                    )
            except FileExistsError:
                raise ReaderError(_CONFLICT) from None
            finally:
                try:
                    os.unlink(tmp, dir_fd=fd)
                except FileNotFoundError:
                    pass
        return dict(
            path=path,
            sha256=hashlib.sha256(raw).hexdigest(),
            bytes=len(raw),
            created=expected is None,
        )
