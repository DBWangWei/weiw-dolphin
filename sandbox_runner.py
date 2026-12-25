"""Isolated tool sessions with optional brokered HTTP. Never run model code in the reader.

The application supplies a private text snapshot and validates the proposed
changes it reads back. No host document path is accepted here.
"""

import ctypes
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import sandbox_http
from errors import ReaderError

_MIB = 1024 * 1024
_MAX_FILE = 12 * _MIB
_MAX_INPUT = 16 * _MIB
_MAX_SCRIPT = 64 * 1024
_MAX_OUTPUT = 32 * 1024
_WALL_SECONDS = 10
_SIZE_ERROR = "工具文件超出大小或数量限制。"
_ACCESS_ERROR = "沙箱文件必须是临时目录内的普通文本文件，不能使用路径或链接。"
_LAUNCH_ERROR = "无法启动隔离工具。请检查本机沙箱支持和运行环境。"
_MAC = "macOS Seatbelt"
_EXEC = "/usr/bin/sandbox-exec"
_FRAMEWORK = Path(
    "/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/Current"
)
_INTERPRETER = "Resources/Python.app/Contents/MacOS/Python"


def _docker_cli():
    binary = shutil.which("docker")
    if not binary:
        return []
    endpoint = (
        "npipe:////./pipe/docker_engine"
        if os.name == "nt"
        else "unix:///var/run/docker.sock"
    )
    return [binary, "--host", endpoint]


def backend():
    if (
        sys.platform == "darwin"
        and Path(_EXEC).is_file()
        and (_FRAMEWORK / _INTERPRETER).is_file()
    ):
        return _MAC
    if (
        sys.platform in ("linux", "win32")
        and os.getenv("WEIW_READER_DOCKER") == "1"
        and (cli := _docker_cli())
    ):
        try:
            probe = subprocess.run(
                [*cli, "image", "inspect", _IMAGE],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if not probe.returncode:
            return _DOCKER
    return ""


def _filename(name):
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126}", name
    ):
        raise ReaderError(_ACCESS_ERROR)
    return name


def _encode(value):
    if not isinstance(value, str):
        raise ReaderError("沙箱只接受 UTF-8 文本。")
    try:
        return value.encode("utf-8")
    except UnicodeError as exc:
        raise ReaderError("沙箱只接受 UTF-8 文本。") from exc


def _decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeError as exc:
        raise ReaderError("沙箱输出文件不是 UTF-8 文本。") from exc


def _output(data):
    suffix = "\n…（输出已截断）" if len(data) > _MAX_OUTPUT else ""
    return data[:_MAX_OUTPUT].decode("utf-8", "replace") + suffix


# Dynamic loader needs the root directory itself, not its descendants.
# No process-fork, network, IPC or generic exec grant. Each invocation sees
# only its designated interpreter. Scratch files cannot be executed or linked.
_PROFILE = """
(version 1)
(deny default)
(allow file-read* (literal "/") (literal "/dev/urandom") (literal "/dev/random")
                  (subpath (param "WORK")))
(allow file-read* file-map-executable process-exec (literal (param "PROGRAM")))
(allow file-write-data file-write-create file-write-unlink
       (require-all (subpath (param "WORK")) (vnode-type REGULAR-FILE)))
(deny file-link)
"""
_PYTHON_PROFILE = """
(allow file-read* file-map-executable
       (literal (param "LIB"))
       (require-all (subpath (param "STDLIB")) (require-not (subpath (param "SITE")))))
"""

# preexec_fn is unsafe in the threaded workspace. Apply hard limits in an
# isolated, trusted launcher before replacing it with the system sandbox.
_RESOURCE_LIMITS = """
import os, resource, sys
for kind, n in ((resource.RLIMIT_CPU,5), (resource.RLIMIT_CORE,0),
                (resource.RLIMIT_FSIZE,12*1024*1024), (resource.RLIMIT_NOFILE,64)):
    resource.setrlimit(kind, (n,n))
"""
_LIMITS = _RESOURCE_LIMITS + "os.execv(sys.argv[1], sys.argv[1:])"
_PYTHON = """
import sys
sys.path.insert(0, '.')
stream = sys.stdin.buffer
source = stream.read(int(stream.readline())) if sys.argv[-1] == '--reader-http' else stream.read()
exec(compile(source, '<sandbox>', 'exec'), {'__name__': '__main__'})
"""


# In a brokered invocation stdin contains exactly one framed source program
# followed by responses. The trusted bootstrap runs *inside* the OS sandbox.
_BASH_HTTP = "IFS= read -r -d '' __weiw_program && eval \"$__weiw_program\""
_HTTP_WALL = 35


def _mac_command(root, name, *, http=False):
    profile = _PROFILE
    params = {"WORK": str(root)}
    if name == "python":
        framework = _FRAMEWORK.resolve(strict=True)
        lib = framework / "lib" / ("python" + framework.name)
        params.update(LIB=framework / "Python3", STDLIB=lib, SITE=lib / "site-packages")
        profile += _PYTHON_PROFILE
        cmd = [
            str(framework / _INTERPRETER),
            "-IBS",
            "-X",
            "utf8",
            "-c",
            _PYTHON,
            *(["--reader-http"] if http else []),
        ]
    else:
        cmd = [
            "/bin/bash",
            "--noprofile",
            "--norc",
            *(["-c", _BASH_HTTP] if http else ["-s"]),
        ]
    params["PROGRAM"] = cmd[0]
    # Select the native universal binaries even under a Rosetta Homebrew.
    arm = (
        subprocess.run(
            ["/usr/sbin/sysctl", "-in", "hw.optional.arm64"],
            capture_output=True,
            timeout=2,
        ).stdout.strip()
        == b"1"
    )
    arch = ["/usr/bin/arch", "-arm64"] if arm else []
    args = [sys.executable, "-IBS", "-c", _LIMITS, *arch, _EXEC]
    for key, value in params.items():
        args.extend(["-D", f"{key}={value}"])
    return [*args, "-p", profile, *cmd]


def _check_storage(root):
    total = 0
    with os.scandir(root) as entries:
        for count, entry in enumerate(entries, 1):
            try:
                total += entry.stat(follow_symlinks=False).st_size
            except FileNotFoundError:
                continue
            if count > 256 or total > 32 * _MIB:
                raise ReaderError(_SIZE_ERROR)


def _wait_mac(proc, root, timeout=None):
    # Darwin does not enforce RLIMIT_AS. Sample the resident size in
    # proc_taskinfo instead, and cap the aggregate scratch directory.
    info = ctypes.create_string_buffer(128)
    inspect = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    deadline = time.monotonic() + (timeout or _WALL_SECONDS)
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            raise ReaderError("工具运行超时，已终止。")
        length = inspect(proc.pid, 4, 0, info, len(info))
        if length >= 16 and int.from_bytes(info[8:16], "little") > 512 * _MIB:
            raise ReaderError("工具内存超过限制，已终止。")
        _check_storage(root)
        time.sleep(0.025)
    _check_storage(root)


def _exchange(proc, name, data, broker, errors):
    # All input here is untrusted, including the frame boundaries. Nothing
    # from the guest can select another tool or grant more permissions.
    marker, end = sandbox_http.FRAME, sandbox_http.END
    account = bytearray()

    def collect(chunk):
        account.extend(chunk[: max(0, _MAX_OUTPUT + 1 - len(account))])

    try:
        with proc.stdin as channel:
            channel.write(sandbox_http.program(name, data))
            channel.flush()
            buffer = b""
            while chunk := proc.stderr.read1(8192):
                buffer += chunk
                while buffer:
                    index = buffer.find(marker)
                    if index < 0:
                        keep = len(marker) - 1
                        collect(buffer[:-keep])
                        buffer = buffer[-keep:]
                        break
                    collect(buffer[:index])
                    buffer = buffer[index:]
                    stop = buffer.find(end, len(marker))
                    if (
                        len(buffer) if stop < 0 else stop
                    ) > sandbox_http.MAX_FRAME + len(marker):
                        raise ReaderError("程序联网参数过长。")
                    if stop < 0:
                        break
                    response = broker.handle(name, buffer[len(marker) : stop])
                    channel.write(response)
                    channel.flush()
                    buffer = buffer[stop + len(end) :]
            collect(buffer)
    except BrokenPipeError:
        pass
    except Exception as exc:
        errors.append(exc)
        if proc.poll() is None:
            proc.kill()
    return account


def _run_http(cmd, name, data, broker, *, root=None, env=None, container=None):
    # stdout and stderr must both be drained while the sandbox is waiting
    # for an HTTP reply. Keep the original CPU, memory and output caps.
    out, err, errors = bytearray(), bytearray(), []
    with subprocess.Popen(
        cmd,
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        start_new_session=bool(root),
    ) as proc:
        stdout = threading.Thread(target=_drain, args=(proc.stdout, out, _MAX_OUTPUT))

        def exchange():
            err.extend(_exchange(proc, name, data, broker, errors))

        channel = threading.Thread(target=exchange)
        stdout.start()
        channel.start()
        try:
            if root:
                _wait_mac(proc, root, timeout=_HTTP_WALL)
            else:
                proc.wait(timeout=_HTTP_WALL)
        except subprocess.TimeoutExpired as exc:
            raise ReaderError("工具运行超时，已终止。") from exc
        finally:
            if proc.poll() is None:
                if root:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.kill()
                if container:
                    container.close()
                proc.wait()
            channel.join()
            stdout.join()
    if errors:
        raise errors[0]
    if proc.returncode == 125 and container:
        raise ReaderError(_DOCKER_ERROR)
    return proc.returncode, out, err


def _run_mac(root, name, script, broker=None):
    env = {"HOME": str(root), "TMPDIR": str(root), "LANG": "C", "PATH": "/bin:/usr/bin"}
    if broker:
        status, out, err = _run_http(
            _mac_command(root, name, http=True),
            name,
            script,
            broker,
            root=root,
            env=env,
        )
        return dict(status=status, stdout=_output(out), stderr=_output(err))
    # Unlinked, bounded standard streams prevent pipe deadlocks and stop
    # large outputs from growing the reader's heap. No other FDs survive.
    with (
        tempfile.TemporaryFile() as stdin,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        stdin.write(script)
        stdin.seek(0)
        proc = subprocess.Popen(
            _mac_command(root, name),
            cwd=root,
            env=env,
            close_fds=True,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        try:
            _wait_mac(proc, root)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
        stdout.seek(0)
        stderr.seek(0)
        return dict(
            status=proc.returncode,
            stdout=_output(stdout.read(_MAX_OUTPUT + 1)),
            stderr=_output(stderr.read(_MAX_OUTPUT + 1)),
        )


def _read_mac(path, limit):
    # The worker has exited. Still validate the file type and compare
    # identities before reading any data into the reader process.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ReaderError(_ACCESS_ERROR)
    if info.st_size > limit:
        raise ReaderError(_SIZE_ERROR)
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ReaderError(_ACCESS_ERROR)
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ReaderError(_SIZE_ERROR)
    return _decode(data)


# Optional Linux-container runtime. Only a locally installed image is used.
# The tool sees neither a bind mount nor the Docker socket. The idle PID 1
# bounds task lifetime if the reader dies. One remaining PID for "docker exec"
# prevents additional processes, even if a script is submitted through Bash.
_DOCKER = "Docker + Landlock"
_IMAGE = "python:3.12-slim-bookworm"
_DOCKER_ERROR = "隔离工具不可用。请确认本地 Docker、预装的 python:3.12-slim-bookworm 镜像及 Linux Landlock 支持。"

# This helper always starts under isolated Python, without /work on sys.path.
# Load the action script only after the OS restrictions are in force.
_CONTAINER_HELPER = (
    _RESOURCE_LIMITS
    + """
import ctypes, json, stat, struct
mode = sys.argv[1]
if mode == 'init':
    for name, text in json.load(sys.stdin.buffer).items():
        with open(name, 'xb') as out:
            out.write(text.encode('utf-8'))
    sys.exit(0)
if mode == 'read':
    name, limit = sys.argv[2], int(sys.argv[3])
    try:
        st = os.lstat(name)
    except FileNotFoundError:
        sys.exit(3)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        sys.exit(4)
    if st.st_size > limit:
        sys.exit(5)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        if not os.path.samestat(st, os.fstat(f.fileno())):
            sys.exit(4)
        sys.stdout.buffer.write(f.read(limit+1))
    sys.exit(0)

# Landlock ABI 1. Do not fall back to unrestricted exec on older kernels.
# Linux uses the same syscall numbers for these two architectures.
arch = os.uname().machine
if arch not in ('x86_64', 'aarch64'):
    sys.exit(125)
libc = ctypes.CDLL(None)
def landlock(number, *args):
    result = libc.syscall(number, *args)
    if result < 0:
        sys.exit(125)
    return result

EXEC, WRITE, READ, LIST = 1, 2, 4, 8
handled = ctypes.c_uint64(EXEC | WRITE | READ | LIST)
rules = landlock(444, ctypes.byref(handled), 8, 0)
def grant(path, access):
    fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    record = ctypes.create_string_buffer(struct.pack('=Qi', access, fd))
    landlock(445, rules, 1, ctypes.byref(record), 0)
    os.close(fd)

grant('/work', READ | LIST | WRITE)
if mode == 'bash':
    # The ELF loader may need EXEC as well. Restrict READ to the shell
    # and its exact dependencies so the loader cannot run Python directly.
    loader = '/lib64/ld-linux-x86-64.so.2' if arch == 'x86_64' else '/lib/ld-linux-aarch64.so.1'
    grant('/bin/bash', EXEC | READ)
    grant(loader, EXEC | READ)
    for lib in ('libc.so.6', 'libtinfo.so.6'):
        grant('/lib/' + arch + '-linux-gnu/' + lib, READ)
elif mode == 'python':
    grant('/usr/local/lib/python3.12', READ | LIST)
    grant('/usr/lib', READ | LIST)
else:
    sys.exit(125)
landlock(446, rules, 0)
os.close(rules)
os.environ.clear()
os.environ.update(HOME='/work', TMPDIR='/work', PATH='/bin:/usr/bin', LANG='C.UTF-8')
if mode == 'bash':
    flags = ['-c', """
    + repr(_BASH_HTTP)
    + """] if sys.argv[-1] == '--reader-http' else ['-s']
    os.execv('/bin/bash', ['/bin/bash', '--noprofile', '--norc', *flags])
"""
    + _PYTHON
)


def _drain(stream, out, limit):
    with stream:
        out.extend(stream.read(limit + 1))
        while stream.read(65536):
            pass


class _Container:
    def __init__(self):
        self.docker = _docker_cli()
        if not self.docker:
            raise ReaderError(_DOCKER_ERROR)
        self.name = "weiw-reader-" + secrets.token_hex(16)

    def start(self, files):
        cmd = [
            *self.docker,
            "run",
            "--detach",
            "--rm",
            "--name",
            self.name,
            "--pull=never",
            "--network=none",
            "--ipc=none",
            "--cap-drop=ALL",
            "--user=65534:65534",
            "--security-opt=no-new-privileges",
            "--pids-limit=2",
            "--memory=512m",
            "--memory-swap=512m",
            "--cpus=1",
            "--read-only",
            "--log-driver=none",
            "--tmpfs",
            "/work:rw,nosuid,nodev,noexec,size=32m,uid=65534,gid=65534,mode=0700",
            "--workdir=/work",
            "--entrypoint=/usr/local/bin/python3",
            _IMAGE,
            "-IBS",
            "-c",
            "import time; time.sleep(1200)",
        ]
        if subprocess.run(cmd, capture_output=True, timeout=10).returncode:
            raise ReaderError(_DOCKER_ERROR)
        payload = json.dumps(
            {k: v.decode() for k, v in files.items()}, ensure_ascii=False
        )
        if self.execute("init", data=payload.encode())[0]:
            raise ReaderError(_DOCKER_ERROR)

    def close(self):
        # --rm + the PID 1 lifetime are a backup if the daemon disconnects.
        try:
            subprocess.run(
                [*self.docker, "rm", "-f", self.name], capture_output=True, timeout=5
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def execute(self, mode, *args, data=b"", limit=_MAX_OUTPUT, broker=None):
        cmd = [
            *self.docker,
            "exec",
            "-i",
            self.name,
            "/usr/local/bin/python3",
            "-IBS",
            "-c",
            _CONTAINER_HELPER,
            mode,
            *args,
            *(["--reader-http"] if broker else []),
        ]
        if broker:
            return _run_http(cmd, mode, data, broker, container=self)
        stdout, stderr = bytearray(), bytearray()
        with tempfile.TemporaryFile() as stdin:
            stdin.write(data)
            stdin.seek(0)
            with subprocess.Popen(
                cmd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ) as proc:
                drains = [
                    threading.Thread(target=_drain, args=(proc.stdout, stdout, limit)),
                    threading.Thread(
                        target=_drain, args=(proc.stderr, stderr, _MAX_OUTPUT)
                    ),
                ]
                for thread in drains:
                    thread.start()
                try:
                    proc.wait(timeout=_WALL_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    proc.kill()
                    self.close()
                    raise ReaderError("工具运行超时，已终止。") from exc
                finally:
                    for thread in drains:
                        thread.join()
        if proc.returncode == 125:
            raise ReaderError(_DOCKER_ERROR)
        return proc.returncode, stdout, stderr

    def run(self, name, data, broker=None):
        status, out, err = self.execute(
            name, data=data, **({"broker": broker} if broker else {})
        )
        return dict(status=status, stdout=_output(out), stderr=_output(err))

    def read(self, name, limit):
        status, out, _ = self.execute("read", name, str(limit), limit=limit)
        if status == 3:
            return None
        if status == 5 or len(out) > limit:
            raise ReaderError(_SIZE_ERROR)
        if status:
            raise ReaderError(_ACCESS_ERROR)
        return _decode(out)


class Sandbox:
    """One tool loop, including any follow-up calls. All lengths are bytes."""

    def __init__(self, files, *, python, bash):
        self.enabled = {"python": python is True, "bash": bash is True}
        self.files = {_filename(name): _encode(value) for name, value in files.items()}
        sizes = [len(data) for data in self.files.values()]
        if (
            len(sizes) > 256
            or sum(sizes) > _MAX_INPUT
            or max(sizes, default=0) > _MAX_FILE
        ):
            raise ReaderError(_SIZE_ERROR)
        self._tmp = None
        self._container = None
        self._active = False

    def __enter__(self):
        if self._active or not any(self.enabled.values()):
            raise ReaderError("请先启用需要的工具。")
        mode = backend()
        if mode not in (_MAC, _DOCKER):
            raise ReaderError(_LAUNCH_ERROR)
        try:
            if mode == _DOCKER:
                self._container = _Container()
                self._container.start(self.files)
                self._active = True
                return self
            self._tmp = tempfile.TemporaryDirectory(
                prefix="weiw-tool-", dir="/private/tmp"
            )
            self._root = Path(self._tmp.name)
            for name, data in self.files.items():
                with (self._root / name).open("xb") as f:
                    f.write(data)
            self._active = True
            return self
        except (OSError, subprocess.SubprocessError, ReaderError) as exc:
            self.__exit__(None, None, None)
            if isinstance(exc, ReaderError):
                raise
            raise ReaderError(_LAUNCH_ERROR) from exc

    def __exit__(self, *args):
        self._active = False
        if self._container:
            self._container.close()
            self._container = None
        if self._tmp:
            self._tmp.cleanup()
            self._tmp = None

    def run(self, name, code, *, broker=None):
        if not self._active or not isinstance(name, str) or not self.enabled.get(name):
            raise ReaderError("没有启用这个工具。")
        data = _encode(code)
        if not code.strip() or len(data) > _MAX_SCRIPT or "\x00" in code:
            raise ReaderError("工具程序无效或超过 64 KiB。")
        try:
            if self._container:
                return self._container.run(name, data, broker)
            return _run_mac(self._root, name, data, broker)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReaderError(_LAUNCH_ERROR) from exc

    def import_text(self, name, text):
        """Create a fresh scratch file between invocations. Never replace guest files."""
        if not self._active:
            raise ReaderError(_ACCESS_ERROR)
        name = _filename(name)
        if name.lower() in {"source.txt", "actions.jsonl", "canvas.py"}:
            raise ReaderError(_ACCESS_ERROR)
        data = _encode(text)
        if len(data) > _MAX_FILE:
            raise ReaderError(_SIZE_ERROR)
        try:
            if self._container:
                payload = json.dumps({name: text}, ensure_ascii=False).encode()
                if self._container.execute("init", data=payload)[0]:
                    raise ReaderError(_ACCESS_ERROR)
            else:
                with (self._root / name).open("xb") as out:
                    out.write(data)
                _check_storage(self._root)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReaderError("无法创建沙箱副本，请换用未占用的临时文件名。") from exc

    def read(self, name, limit):
        if not self._active or type(limit) is not int or limit < 0:
            raise ReaderError(_ACCESS_ERROR)
        try:
            name, limit = _filename(name), min(limit, _MAX_FILE)
            if self._container:
                return self._container.read(name, limit)
            return _read_mac(self._root / name, limit)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ReaderError(_ACCESS_ERROR) from exc
