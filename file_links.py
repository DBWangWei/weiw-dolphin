"""User-only actions for files in authenticated, recorded write receipts."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from errors import ReaderError
from shared_files import SharedFolder

_NATIVE = {"open_file", "edit_file", "reveal_file"}
_COPY = {"copy_path", "copy_shell_path", "copy_shell_dir", "copy_cd"}
_STALE = "共享文件记录已失效，请检查文件和当前共享目录。"


def describe(receipt):
    # Compute this on the host so path separators match the machine holding
    # the file. Merely displaying a historical message must not touch disk.
    path = Path(receipt["folder"]) / receipt["path"]
    return dict(
        path=receipt["path"],
        folder=receipt["folder"],
        created=receipt["created"],
        bytes=receipt["bytes"],
        fullPath=str(path),
        directory=str(path.parent),
        platform=sys.platform,
    )


def _launch(path, operation):
    """Always pass a literal absolute path, never a shell command."""
    try:
        if sys.platform == "darwin":
            flags = {"open_file": [], "edit_file": ["-e"], "reveal_file": ["-R"]}
            subprocess.run(
                ["/usr/bin/open", *flags[operation], str(path)],
                timeout=10,
                check=True,
                capture_output=True,
            )
        elif sys.platform == "win32":
            root = Path(os.environ["SYSTEMROOT"])
            if operation == "open_file":
                os.startfile(str(path), "open")
            elif operation == "edit_file":
                subprocess.Popen([str(root / "System32" / "notepad.exe"), str(path)])
            else:
                subprocess.Popen([str(root / "explorer.exe"), "/select,", str(path)])
        elif operation == "edit_file":
            for app in (
                "gnome-text-editor",
                "gedit",
                "kate",
                "xed",
                "mousepad",
                "code",
            ):
                editor = shutil.which(app)
                if editor:
                    subprocess.Popen([editor, str(path)])
                    return
            raise ReaderError(
                "未找到可用的文本编辑器，请复制完整路径后在编辑器中打开。"
            )
        else:
            target = path.parent if operation == "reveal_file" else path
            subprocess.Popen(["xdg-open", str(target)])
    except (OSError, KeyError, subprocess.SubprocessError) as exc:
        raise ReaderError("系统无法打开此文件，请核对文件关联或复制完整路径。") from exc


def _checked_path(workspace, key, receipt, operation):
    grant = workspace._active_folder(workspace.agents[key])
    if (
        str(grant.path) != receipt["folder"]
        or receipt.get("folderIdentity", grant.identity) != grant.identity
    ):
        raise ReaderError("共享目录已切换，请先核对本条记录的目录。")
    # This is a user's native file action. Even if the file has since become
    # an open canvas the user may reveal it. Keep all other path safeguards.
    folder = SharedFolder(
        grant.path, (workspace.directory, Path(__file__).resolve().parent)
    )
    if grant.identity != folder.identity:
        raise ReaderError(_STALE)
    item = folder.read(receipt["path"])
    path = folder.path / receipt["path"]
    if operation == "reveal_file":
        return path
    if receipt.get("sha256") and receipt["sha256"] != item["sha256"]:
        raise ReaderError("文件在写入后已改变，请从文件管理器核对后打开。")
    try:
        info = path.lstat()
    except OSError as exc:
        raise ReaderError(_STALE) from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or (os.name != "nt" and info.st_mode & 0o111)
        or (
            os.name == "nt"
            and path.suffix.lower() in os.environ.get("PATHEXT", "").lower().split(";")
        )
    ):
        raise ReaderError("不能从共享记录启动可执行文件或链接。")
    return path


def handle(workspace, raw):
    # No path, program, argument or URL from the browser is ever dispatched.
    operation, job, index = raw.get("operation"), raw.get("job"), raw.get("index")
    keys = {"action", "operation", "job", "index", "opened", "documentId"}
    if (
        not isinstance(operation, str)
        or operation not in _NATIVE | _COPY
        or not isinstance(job, str)
        or type(index) is not int
        or index < 0
    ):
        raise ReaderError(_STALE)
    if operation in _COPY:
        keys.add("copied")
        if type(raw.get("copied")) is not bool:
            raise ReaderError(_STALE)
    if set(raw) != keys:
        raise ReaderError(_STALE)
    with workspace.lock:
        key = workspace.check_opened(raw).doc_id
        item = workspace.chat.get(job) or workspace.jobs.get(job)
        if (
            not item
            or item.get("documentId") != key
            or index >= len(item.get("sharedWrites", ()))
        ):
            raise ReaderError(_STALE)
        receipt = item["sharedWrites"][index]
        fields = dict(
            action=operation,
            index=index,
            origin="user",
            folder=receipt["folder"],
            path=receipt["path"],
        )
        workspace.journal.append(key, job, "shared.request", fields)
        try:
            path = (
                _checked_path(workspace, key, receipt, operation)
                if operation in _NATIVE
                else None
            )
        except ReaderError as exc:
            workspace.journal.append(
                key,
                job,
                "shared.result",
                dict(fields, status="error", message=str(exc)),
            )
            raise
    # A slow native application launch must not stall the workspace's worker queue.
    try:
        if path is not None:
            _launch(path, operation)
        elif not raw["copied"]:
            raise ReaderError("浏览器未能自动复制，请手动复制所选内容。")
    except ReaderError as exc:
        workspace.journal.append(
            key, job, "shared.result", dict(fields, status="error", message=str(exc))
        )
        raise
    workspace.journal.append(key, job, "shared.result", dict(fields, status="ok"))
    return {"ok": True}
