"""Single-hop public HTTP transport for the two opt-in sandbox clients.

Never give a sandbox a socket. Re-validate and pin DNS per hop, use a fresh
client with no ambient credentials and leave redirects to the logged broker.
"""

import concurrent.futures
import http.client
import io
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from errors import ReaderError
from version import APP_VERSION

MAX_BODY = 1 << 20
MAX_HEADERS = 64 << 10
_ALLOWED = ("Accept", "Accept-Language", "User-Agent")
_INVALID = (
    "仅允许公开 HTTP 或 HTTPS 地址的 GET / HEAD 请求，使用默认端口且不能包含凭据。"
)
_DENIED = "目标包含非公网地址，已阻止访问。"
_FAKE = "系统 DNS 返回代理或测试网段地址。请检查本机代理的 DNS 设置，或改用 Codex 联网搜索。"
_TOO_BIG = "响应超过 1 MiB 或响应头过大。"
_FAILED = "无法读取公开网址，请检查地址、TLS 证书或网络连接。"
_TIMEOUT = "访问公开网址超时。"
_BENCHMARK = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)
# Conservatively exclude tunnels, address translators and platform service IPs
# across Python versions with differing ipaddress special-use classifications.
_EXCLUDED = tuple(
    ipaddress.ip_network(s)
    for s in (
        "192.0.0.0/24",
        "192.88.99.0/24",
        "168.63.129.16/32",
        "2001::/23",
        "2002::/16",
        "3fff::/20",
    )
)
_V6_PUBLIC = ipaddress.ip_network("2000::/3")


# getaddrinfo has no per-call timeout. Bound abandoned DNS work as well as
# caller wait time. A late DNS result cannot initiate a socket or log a send.
_DNS_SLOTS = threading.BoundedSemaphore(8)


def _resolve(host, port, timeout):
    result = concurrent.futures.Future()

    def lookup():
        try:
            result.set_result(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception as exc:
            result.set_exception(exc)
        finally:
            _DNS_SLOTS.release()

    if not _DNS_SLOTS.acquire(blocking=False):
        raise ReaderError("DNS 正忙，请稍后再试。")
    try:
        threading.Thread(target=lookup, daemon=True).start()
    except RuntimeError:
        _DNS_SLOTS.release()
        raise ReaderError(_FAILED) from None
    try:
        return result.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        raise ReaderError(_TIMEOUT) from None


def _pin(host, port, timeout=10):
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if (
            len(host) > 253
            or "." not in host
            or not host.rsplit(".", 1)[1][0:1].isalpha()
            or host.endswith(
                (
                    ".localhost",
                    ".local",
                    ".lan",
                    ".internal",
                    ".home",
                    ".onion",
                    ".arpa",
                    ".localdomain",
                )
            )
            or any(
                not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
        ):
            raise ReaderError(_INVALID)
        records = _resolve(host, port, timeout)
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses:
        raise ReaderError(_FAILED)
    # Some system proxies add benchmark-only placeholder answers alongside
    # real addresses. Never connect to a placeholder. A private answer still
    # blocks the whole request even if a public candidate also exists.
    addresses = [ip for ip in addresses if not any(ip in net for net in _BENCHMARK)]
    if not addresses:
        raise ReaderError(_FAKE)
    for ip in addresses:
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (ip.version == 6 and ip not in _V6_PUBLIC)
            or any(ip in net for net in _EXCLUDED)
        ):
            raise ReaderError(_DENIED)
    return str(min(addresses, key=lambda ip: ip.version))


def _target(url):
    if (
        not isinstance(url, str)
        or len(url) > 8192
        or re.search(r"[\\\x00-\x20\x7f]", url)
    ):
        raise ReaderError(_INVALID)
    parts = urlsplit(url)
    port = {"http": 80, "https": 443}.get(parts.scheme)
    if (
        not port
        or not parts.hostname
        or "@" in parts.netloc
        or "%" in parts.netloc
        or parts.port not in (None, port)
    ):
        raise ReaderError(_INVALID)
    host = parts.hostname.encode("idna").decode("ascii").lower()
    if ":" in host:
        host = str(ipaddress.IPv6Address(host))
    authority = f"[{host}]" if ":" in host else host
    if (
        parts.netloc.lower() not in (authority, f"{authority}:{port}")
        and parts.netloc.isascii()
    ):
        raise ReaderError(_INVALID)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/?%:@!$&'()*+,;=-._~")
    return parts.scheme, host, port, path, query


def _headers(headers):
    if not isinstance(headers, dict) or len(headers) > len(_ALLOWED):
        raise ReaderError("不支持的请求头。")
    result = {"Accept-Encoding": "identity", "Connection": "close"}
    for key, value in headers.items():
        if (
            not isinstance(key, str)
            or key.title() not in _ALLOWED
            or key.title() in result
            or not isinstance(value, str)
            or not re.fullmatch("[ -~]{1,512}", value)
            or not value.strip()
        ):
            raise ReaderError("仅允许 Accept、Accept-Language 和 User-Agent 请求头。")
        result[key.title()] = value.strip()
    result.setdefault("User-Agent", f"dolphin/{APP_VERSION}")
    return result


def _response(status, headers, body):
    if (
        len(body) > MAX_BODY
        or sum(len(k) + len(v) for k, v in headers.items()) > MAX_HEADERS
    ):
        raise ReaderError(_TOO_BIG)
    clean = {
        k.title(): v
        for k, v in headers.items()
        if k.lower()
        not in (
            "set-cookie",
            "set-cookie2",
            "www-authenticate",
            "proxy-authenticate",
            "authentication-info",
        )
    }
    if body and clean.get("Content-Encoding", "identity").lower() != "identity":
        raise ReaderError("网页未提供未压缩的响应。")
    return status, clean, body


def _http_adapter(method, scheme, host, address, path, query, headers, timeout):
    try:
        import requests
    except ImportError:
        try:
            from pip._vendor import requests
        except ImportError:
            raise ReaderError("请在启动工作台的 Python 环境中安装 requests。") from None
    # Using the adapter directly avoids Session's netrc, proxies, cookie jar
    # and redirect processing (even computing a next request can drain a body).
    authority = f"[{address}]" if ":" in address else address
    headers["Host"] = f"[{host}]" if ":" in host else host
    url = urlunsplit((scheme, authority, path, query, ""))
    prepared = requests.Request(method, url, headers=headers).prepare()
    with closing(requests.adapters.HTTPAdapter(max_retries=0)) as adapter:
        if scheme == "https":
            adapter.poolmanager.connection_pool_kw.update(
                server_hostname=host, assert_hostname=host
            )
        try:
            with adapter.send(
                prepared, stream=True, verify=True, timeout=timeout, proxies={}
            ) as response:
                body = (
                    b""
                    if method == "HEAD"
                    else response.raw.read(MAX_BODY + 1, decode_content=False)
                )
                return _response(response.status_code, response.headers, body)
        except ReaderError:
            raise
        except requests.exceptions.Timeout:
            raise ReaderError(_TIMEOUT) from None
        except Exception:
            # urllib3 errors vary across standalone and pip-vendored requests.
            raise ReaderError(_FAILED) from None


def _environment():
    return {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}


def _worker():
    # Only trusted application code runs here. Parameters are data on stdin.
    try:
        status, headers, body = _http_adapter(*json.load(sys.stdin.buffer))
    except ReaderError as exc:
        status, headers, body = 0, str(exc), b""
    sys.stdout.buffer.write(json.dumps([status, headers]).encode() + b"\n" + body)


def _requests(
    method, scheme, host, port, address, path, query, headers, timeout, on_send
):
    # requests' read timeout applies to each socket operation, not to the
    # entire response. Kill an isolated one-shot helper at the hard deadline
    # so a slow drip cannot hold a workbench thread or leak a connection.
    args = [
        sys.executable,
        "-IB",
        "-c",
        "import sys; sys.path.insert(0,sys.argv[1]); import public_http; public_http._worker()",
        str(Path(__file__).resolve().parent),
    ]
    data = json.dumps(
        [method, scheme, host, address, path, query, headers, timeout]
    ).encode()
    if on_send:
        on_send()
    reply = subprocess.run(
        args,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=_environment(),
        timeout=timeout,
    )
    if reply.returncode:
        raise ReaderError(_FAILED)
    info, _, body = reply.stdout.partition(b"\n")
    status, headers = json.loads(info)
    if not status:
        raise ReaderError(headers)
    return status, headers, body


def _curl(method, scheme, host, port, address, path, query, headers, timeout, on_send):
    program = (
        Path(os.environ["SYSTEMROOT"]) / "System32" / "curl.exe"
        if os.name == "nt"
        else Path("/usr/bin/curl")
    )
    if not program.is_file():
        raise ReaderError("找不到系统 curl。")
    # -q must be first to prevent processing .curlrc. The guest supplies no
    # command-line arguments, filenames, redirection targets or configuration.
    args = [
        str(program),
        "-q",
        "--silent",
        "--globoff",
        "--noproxy",
        "*",
        "--proto",
        "=http,https",
        "--http1.1",
        "--include",
        "--max-time",
        str(timeout),
    ]
    if method == "HEAD":
        args.append("--head")
    else:
        args.extend(["--max-filesize", str(MAX_BODY)])
    if host != address:
        ip = f"[{address}]" if ":" in address else address
        args.extend(["--resolve", f"{host}:{port}:{ip}"])
    for key, value in headers.items():
        args.extend(["--header", f"{key}: {value}"])
    authority = f"[{host}]" if ":" in host else host
    args.extend(["--url", urlunsplit((scheme, authority, path, query, ""))])
    if on_send:
        on_send()
    with subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=_environment(),
    ) as proc:
        try:
            raw = proc.stdout.read(MAX_BODY + MAX_HEADERS + 1)
            if len(raw) > MAX_BODY + MAX_HEADERS:
                raise ReaderError(_TOO_BIG)
            status = proc.wait(timeout=timeout + 1)
        finally:
            if proc.poll() is None:
                proc.kill()
    if status:
        raise ReaderError({28: _TIMEOUT, 63: _TOO_BIG}.get(status, _FAILED))
    stream = io.BytesIO(raw)
    while True:
        line = stream.readline(4096)
        match = re.match(rb"HTTP/1\.[01] ([1-5][0-9]{2})\b", line)
        if not match:
            raise ReaderError(_FAILED)
        status = int(match[1])
        response_headers = http.client.parse_headers(stream)
        if stream.tell() > MAX_HEADERS:
            raise ReaderError(_TOO_BIG)
        if status >= 200:
            return _response(
                status, response_headers, b"" if method == "HEAD" else stream.read()
            )


def fetch(tool, method, url, *, timeout, headers, on_send=None):
    """Fetch at most one hop. The caller logs and revalidates each redirect."""
    if (
        tool not in ("python", "bash")
        or method not in ("GET", "HEAD")
        or type(timeout) not in (int, float)
        or not 0 < timeout <= 10
    ):
        raise ReaderError(_INVALID)
    start = time.monotonic()
    try:
        fields = _headers(headers)
        scheme, host, port, path, query = _target(url)
        address = _pin(host, port, timeout)
        remaining = round(timeout - (time.monotonic() - start), 3)
        if remaining <= 0:
            raise ReaderError(_TIMEOUT)
        transport = _requests if tool == "python" else _curl
        return transport(
            method, scheme, host, port, address, path, query, fields, remaining, on_send
        )
    except (TimeoutError, subprocess.TimeoutExpired):
        raise ReaderError(_TIMEOUT) from None
    except (OSError, ValueError, http.client.HTTPException, ImportError, KeyError):
        raise ReaderError(_FAILED) from None
