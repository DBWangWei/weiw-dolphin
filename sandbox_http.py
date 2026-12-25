"""Narrow, per-program HTTP bridge. Neither guest can open a socket.

Only the guest's stderr pipe carries requests. Its interpreter is known to the
parent. Replies go back to that same process on stdin, never through a host path.
"""

import base64
import getopt
import json
import re
import time
from urllib.parse import urljoin

from errors import ReaderError

MAX_HOPS = 4
MAX_ATTEMPTS = 8
FRAME = b"\0weiw-http:"
END = b"\0\n"
MAX_FRAME = 16384

# Importable only in a Python invocation with this grant. Respond with binary
# bytes, not executable code. The actual HTTP stack lives on the host.
_REQUESTS = r"""
import base64, json as _json, sys
from urllib.parse import urlencode, urlsplit, urlunsplit

class RequestException(Exception): pass
class HTTPError(RequestException): pass
class _Headers(dict):
    def __getitem__(self, key): return super().__getitem__(key.title())
    def get(self, key, default=None): return super().get(key.title(), default)
    def __contains__(self, key): return super().__contains__(key.title())

class Response:
    def __init__(self, data):
        self.url = data['url']
        self.status_code = data['httpStatus']
        self.headers = _Headers({k.title():v for k,v in data['headers'].items()})
        self.content = base64.b64decode(data['body'])
        self.encoding = self.headers.get('Content-Type','').partition('charset=')[2].split(';')[0].strip('" ') or 'utf-8'
        self.ok = self.status_code < 400
    @property
    def text(self):
        try: return self.content.decode(self.encoding or 'utf-8', errors='replace')
        except LookupError: return self.content.decode('utf-8',errors='replace')
    def json(self, **kwargs): return _json.loads(self.text, **kwargs)
    def raise_for_status(self):
        if not self.ok: raise HTTPError(str(self.status_code)+' '+self.url)
    def __bool__(self): return self.ok
    def __enter__(self): return self
    def __exit__(self,*args): pass

def request(method, url, *, params=None, timeout=8, headers=None, allow_redirects=True):
    if params:
        parts = urlsplit(url)
        query = urlencode(params, doseq=True)
        url = urlunsplit(parts._replace(query=(parts.query+'&' if parts.query else '')+query))
    args = dict(method=method.upper(), url=url, headers=headers or {}, timeout=timeout,
                follow=allow_redirects)
    data = _json.dumps(args, ensure_ascii=True).encode()
    if len(data)>16384: raise RequestException("Request too large")
    sys.stderr.buffer.write(b'\0weiw-http:' + data + b'\0\n')
    sys.stderr.buffer.flush()
    row = _json.loads(sys.stdin.buffer.readline())
    if 'error' in row: raise RequestException(row['error'])
    return Response(row)

def get(url,params=None,**kwargs): return request('GET',url,params=params,**kwargs)
def head(url,**kwargs):
    kwargs.setdefault('allow_redirects',False)
    return request('HEAD',url,**kwargs)
exceptions = sys.modules[__name__]
"""

# Bash 3.2 builtins only. Options are parsed and validated in the broker and
# never forwarded to a native shell. Output redirection stays inside the guest.
_CURL = r"""
curl() {
    local arg status outfile reply
    for arg in "$@"; do
        case "$arg" in *$'\n'*|*$'\r'*) printf '%s\n' 'curl: invalid argument' >&2; return 2;; esac
    done
    { printf '\0weiw-http:'; printf '%s\0' "$@"; printf '\n'; } >&2
    IFS= read -r status && IFS= read -r outfile && IFS= read -r -d '' reply || return 2
    if [ "$status" != 0 ]; then printf 'curl: %s\n' "$reply" >&2; return 1; fi
    if [ -n "$outfile" ]; then printf '%s' "$reply" > "$outfile"; else printf '%s' "$reply"; fi
}
"""


def program(name, script):
    if name == "python":
        setup = (
            "import types,sys\n"
            "_requests = types.ModuleType('requests')\n"
            "sys.modules['requests'] = _requests\n"
            f"exec({_REQUESTS!r}, _requests.__dict__)\n"
            f"exec(compile({script!r}, '<sandbox>', 'exec'), {{'__name__':'__main__'}})\n"
        ).encode()
        return str(len(setup)).encode() + b"\n" + setup
    return _CURL.encode() + script + b"\0"


def _curl(args):
    options, urls = getopt.gnu_getopt(
        args,
        "sfLSIm:o:H:A:X:",
        [
            "silent",
            "fail",
            "location",
            "show-error",
            "head",
            "max-time=",
            "output=",
            "header=",
            "user-agent=",
            "request=",
        ],
    )
    if len(urls) != 1:
        raise ValueError()
    values = dict(
        url=urls[0],
        method="GET",
        follow=False,
        timeout=8,
        headers={},
        output="",
        fail=False,
    )
    for flag, val in options:
        if flag in ("-f", "--fail"):
            values["fail"] = True
        elif flag in ("-L", "--location"):
            values["follow"] = True
        elif flag in ("-I", "--head"):
            values["method"] = "HEAD"
        elif flag in ("-X", "--request"):
            values["method"] = val
        elif flag in ("-m", "--max-time"):
            values["timeout"] = float(val)
        elif flag in ("-o", "--output") and val != "-":
            if not re.fullmatch(r"[\w][\w. -]{0,126}", val):
                raise ValueError()
            values["output"] = val
        elif flag in ("-A", "--user-agent"):
            values["headers"]["User-Agent"] = val
        elif flag in ("-H", "--header"):
            key, sep, value = val.partition(":")
            if not sep:
                raise ValueError()
            values["headers"][key] = value.strip()
    return values


def _parse(name, raw):
    if name == "bash":
        params = _curl(raw.split("\0"))
    else:
        params = json.loads(raw)
        if not isinstance(params, dict) or params.keys() != {
            "url",
            "method",
            "headers",
            "timeout",
            "follow",
        }:
            raise ValueError()
    headers = params["headers"]
    timeout = params["timeout"]
    if (
        not isinstance(params["url"], str)
        or not params["url"]
        or params["method"] not in ("GET", "HEAD")
        or type(timeout) not in (float, int)
        or not 0 < timeout <= 10
        or type(params["follow"]) is not bool
        or not isinstance(headers, dict)
        or not all(isinstance(v, str) for v in headers.values())
    ):
        raise ValueError()
    # Reject invalid escaped surrogates before logging or passing to HTTP libraries.
    json.dumps(params, ensure_ascii=False).encode()
    return params


class Broker:
    """One bounded budget across every program, tool and redirect of one job."""

    def __init__(self, event):
        self.event = event
        self.remaining = MAX_ATTEMPTS
        self.frames = 0

    def handle(self, name, frame):
        import public_http

        # Malformed frames also consume a budget. Return one explicit error
        # for exhaustion, then terminate a guest that keeps writing requests.
        self.frames += 1
        if self.frames > MAX_ATTEMPTS + 1:
            raise ReaderError("程序联网请求过多，已停止执行。")
        fields = dict(tool=name, action="requests" if name == "python" else "curl")
        sent = False

        def on_send():
            nonlocal sent
            self.event("network.sent", dict(fields))
            sent = True

        try:
            raw = frame.decode()
            params = _parse(name, raw)
        except (
            UnicodeError,
            ValueError,
            TypeError,
            RecursionError,
            getopt.GetoptError,
        ):
            self.event(
                "network.request",
                dict(fields, arguments=frame.decode(errors="replace")),
            )
            return self._failed(
                name,
                fields,
                "请求参数无效。仅支持公开网址的 GET / HEAD 和有限选项。",
                False,
            )

        deadline = time.monotonic() + params["timeout"]
        try:
            for hop in range(MAX_HOPS):
                fields.update(params, hop=hop)
                sent = False
                self.event("network.request", dict(fields))
                if self.remaining <= 0:
                    raise ReaderError("已达本次任务的联网次数上限。")
                self.remaining -= 1
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReaderError("请求超时。")
                code, headers, body = public_http.fetch(
                    name,
                    params["method"],
                    params["url"],
                    timeout=remaining,
                    headers=params["headers"],
                    on_send=on_send,
                )
                redirect = (
                    params["follow"]
                    and code in (301, 302, 303, 307, 308)
                    and headers.get("Location")
                )
                if not redirect:
                    reply = _response(name, params, code, headers, body)
                self.event(
                    "network.result",
                    dict(
                        fields,
                        status="ok",
                        httpStatus=code,
                        bytes=len(body),
                        sent=sent,
                        location=redirect or None,
                    ),
                )
                if not redirect:
                    return reply
                if hop == MAX_HOPS - 1:
                    break
                params["url"] = urljoin(params["url"], redirect)
                params["headers"] = {}
        except ReaderError as exc:
            return self._failed(name, fields, str(exc), sent)
        except (OSError, ValueError, OverflowError):
            return self._failed(
                name, fields, "联网请求未完成，请检查地址和响应格式。", sent
            )
        return self._failed(name, fields, "网页重定向次数过多。", sent)

    def _failed(self, name, fields, message, sent):
        self.event(
            "network.result", dict(fields, status="error", sent=sent, message=message)
        )
        if name == "python":
            return json.dumps(dict(error=message)).encode() + b"\n"
        return b"1\n\n" + message.encode() + b"\0"


def _response(name, params, code, headers, body):
    if name == "python":
        return (
            json.dumps(
                dict(
                    url=params["url"],
                    httpStatus=code,
                    headers=headers,
                    body=base64.b64encode(body).decode(),
                )
            ).encode()
            + b"\n"
        )
    if params["fail"] and code >= 400:
        raise ReaderError(f"HTTP {code}")
    if params["method"] == "HEAD":
        body = (
            f"HTTP {code}\r\n"
            + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            + "\r\n"
        ).encode()
    if b"\0" in body:
        raise ReaderError("Bash 仅支持文本响应。")
    return b"0\n" + params["output"].encode() + b"\n" + body + b"\0"
