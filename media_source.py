"""Read-only local media. Hosted URLs name an open handle, never a filesystem path."""

import hashlib
import hmac
import os
import re
import stat
from pathlib import Path

from errors import ReaderError
from file_lock import acquire_lock

# HTMLMediaElement chooses the codec. These are the container types we can serve.
MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".ogv": "video/ogg",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".weba": "audio/webm",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}
_CHANGED = "媒体文件已在工作台外改变，请重新打开。"


def media_ticket(path, token):
    # Native media requests cannot set X-Reader. Bind their ticket to this one
    # open handle and workspace without placing the shared page token in a URL.
    return hmac.digest(token.encode(), path.encode(), "sha256").hex()


def media_url(doc_id, opened, version, token):
    path = f"/media/{doc_id}/{opened}/{version}"
    return path + "?ticket=" + media_ticket(path, token)


def byte_range(header, size):
    """Return [start, stop) for one HTTP bytes range. Reject unsatisfiable ranges."""
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.I)
    if not match or not size:
        raise ValueError("invalid range")
    first, last = match.groups()
    if not first:
        if not last or not int(last):
            raise ValueError("empty suffix")
        return max(0, size - int(last)), size
    start = int(first)
    stop = min(size, int(last) + 1) if last else size
    if start >= stop:
        raise ValueError("range outside resource")
    return start, stop


def _identity(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ReaderError("请选择普通媒体文件，不能打开链接或特殊文件。")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _fingerprint(stream, size):
    # Portable sidecar hint, not a checksum of the entire (potentially huge) video.
    chunk = 64 * 1024
    digest = hashlib.sha256(size.to_bytes(8, "big"))
    if size <= 3 * chunk:
        digest.update(stream.read(size))
    else:
        for offset in (0, (size - chunk) // 2, size - chunk):
            stream.seek(offset)
            digest.update(stream.read(chunk))
    return digest.hexdigest()


class MediaFile:
    """A locked, immutable media source. Opening it never loads a full movie."""

    version = 0
    text = ""
    pdf_revised = False

    def __init__(self, path: Path, data_dir: Path):
        self._lease = None
        self.pdf_spans = []
        try:
            path = Path(path).expanduser()
            self._initial_stat = path.lstat()
            self._identity = _identity(self._initial_stat)
            self._stream_identity = None
            self.path = self.output = path.resolve(strict=True)
            self.name = self.path.name
            self.mime = MEDIA_TYPES.get(self.path.suffix.lower())
            if not self.mime:
                raise ReaderError("不支持此媒体文件格式。")
            self.format = self.mime.partition("/")[0]
            key = os.fsencode(os.path.normcase(self.path))
            self.doc_id = hashlib.sha256(key).hexdigest()[:32]
            self.directory = data_dir / "files" / self.doc_id
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._lease = (self.directory / "reader.lock").open("a+b")
            try:
                acquire_lock(self._lease, blocking=False)
            except BlockingIOError as exc:
                raise ReaderError("文件已在另一个工作台打开。") from exc
            with self.open_stream() as stream:
                self.fingerprint = _fingerprint(
                    stream, os.fstat(stream.fileno()).st_size
                )
            self.assert_current()
        except OSError as exc:
            self.close()
            raise ReaderError("无法读取媒体，请检查文件位置与权限。") from exc
        except Exception:
            self.close()
            raise

    def close(self):
        if self._lease is not None:
            self._lease.close()
            self._lease = None

    def history(self):
        return []

    def assert_current(self):
        if self._lease is None:
            raise ReaderError("文件已关闭，请重新打开。")
        try:
            if _identity(self.path.lstat()) != self._identity:
                raise ReaderError(_CHANGED)
        except OSError as exc:
            raise ReaderError(_CHANGED) from exc

    _check_disk = assert_current

    def open_stream(self):
        """Open a fresh independent cursor for each overlapping seek or playback."""
        self.assert_current()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            stream = os.fdopen(os.open(self.path, flags), "rb")
            try:
                # Path and handle timestamps need not agree on Windows. Match
                # the file itself across APIs, then compare each clock only
                # against earlier observations from the same API.
                info = os.fstat(stream.fileno())
                identity = _identity(info)
                if (
                    not os.path.samestat(self._initial_stat, info)
                    or info.st_size != self._initial_stat.st_size
                    or self._stream_identity not in (None, identity)
                ):
                    raise ReaderError(_CHANGED)
                self.assert_current()
                self._stream_identity = identity
                return stream
            except Exception:
                stream.close()
                raise
        except OSError as exc:
            raise ReaderError(_CHANGED) from exc
