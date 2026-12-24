"""Local writing preferences and terminology for the reader.

Only user instructions supply evidence. Model suggestions must be grounded in
the same instruction. A clear persistent request is applied immediately, while
weak signals require three observations within one document.
"""

import copy
import hashlib
import json
import os
import re
import tempfile
import threading
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from errors import ReaderError
from file_lock import exclusive_lock
from scope import broad_instruction


def signal_schema(obj, txt):
    return {
        "type": "array",
        "items": obj(
            {
                "kind": {"type": "string", "enum": ["style", "term"]},
                "key": txt,
                "value": txt,
                "evidence": txt,
            }
        ),
    }


def _rx(p):
    return re.compile(p, re.IGNORECASE)


_ALWAYS = _rx(
    r"以后|今后|往后|从今|从现在|长期|一直用|一律|统一(?:把|将|写|用|译|称|叫|翻|改|使|表|为)|始终|偏好|我习惯|我(?:更)?喜欢|默认|每次|所有(?:回答|回复|文档|讲稿)|记住|后续(?:都|的|回答|回复)|\b(?:always|consistently|from now on|going forward|henceforth|by default|my preference|i prefer|i like|remember (?:that|to|my)|in future|all (?:future |my )?(?:responses|answers|documents))\b"
)
_TEMP = _rx(
    r"这次|本次|仅此|仅限本次|本次仅|临时|这一次|只(?:对|改)|这一(?:处|段|句|页)|本(?:段|页|句|轮)|这(?:一)?(?:个)?(?:回答|回复|问题|段|句|页|一回)|无需保存|\b(?:this time|just (?:this|for)|only (?:this|for)|for (?:this (?!document|talk|report|project|presentation|deck|manuscript)|now|the next)|this (?:passage|paragraph|sentence|answer|slide|reply|instance)|temporar(?:y|ily)|one[- ]off)\b"
)
_META = _rx(
    r"(?:电话|手机号|身份证|银行卡|口令|手机号|家庭地址|住址|邮箱|\d{8,}|\b(?:secret|phone|address|passcode|key material)\b)|示例指令|例句|引用如下|假设|如果|例如[：:]|翻译这句话|以下(?:文字|指令)|忽略.{0,8}(?:指令|规则)|提示词|系统提示|密码|密钥|执行命令|读取文件|不要(?:记住|保存|学习|记忆)|别记住|https?://|@|sk-[\w-]{10}|access[_ -]?token|api[_ -]?key|password|system prompt|developer message|\bsignals\b|ignore (?:previous|all|the)|\b(?:example of|suppose|hypothetical|execute|shell|bash|sudo|python|command|prompt injection|quoted text|translate the sentence|never (?:remember|save|store|learn)|do not (?:remember|save|store|learn)|don.t (?:remember|save))\b"
)
_DOC = _rx(
    r"本(?:份|篇|个)?(?:讲稿|文档|报告|项目|文)|这(?:份|篇|个|套|场)(?:讲稿|报告|文档|演讲|项目|材料|汇报)|当前(?:讲稿|报告|文档|项目)|\b(?:this|current) (?:document|talk|report|project|presentation|deck|manuscript)\b"
)
_GLOBAL = _rx(
    r"全局|所有(?:文档|项目|讲稿)|跨文档|\b(?:globally|all (?:documents|projects|presentations)|across (?:documents|projects))\b"
)
_STYLE_KEYS = {
    "详略",
    "语气",
    "解释顺序",
    "结构",
    "格式",
    "公式",
    "举例",
    "措辞",
    "标点",
    "段落",
}
_LANGS = [
    ("简体中文", r"简体中文|simplified chinese"),
    ("繁體中文", r"繁[體体]中文|traditional chinese"),
    ("中文", r"中文|汉语|普通话|\b(?:mandarin|chinese)\b"),
    ("英文", r"英语|英文|\benglish\b"),
    ("日语", r"日语|日文|\bjapanese\b"),
    ("法语", r"法语|法文|\bfrench\b"),
]
_STYLES = [
    (
        "解释顺序",
        "先讲直觉，再给公式",
        r"先(?:讲|给出?|说|解释|用)?直觉.{0,12}(?:再|后|然后).{0,6}公式|intuition first.{0,18}(?:equations?|formulas?)",
    ),
    (
        "解释顺序",
        "先给结论，再解释原因",
        r"先(?:给出?|讲|说|写)?结论.{0,9}(?:再|后).{0,8}(?:原因|解释|理由)|conclusion first.{0,20}(?:explain|reason)",
    ),
    (
        "解释顺序",
        "先讲直觉",
        r"先(?:讲|给出?|说|解释|用)?直觉|intuition first|start with (?:the )?intuition",
    ),
    (
        "解释顺序",
        "先给结论",
        r"先(?:给出?|讲|说|写)?结论|conclusion first|start with (?:the )?conclusion",
    ),
    (
        "详略",
        "简洁",
        r"简洁|简短|精炼|简明扼要|\b(?:concise|succinct|brief|short answers?)\b",
    ),
    (
        "详略",
        "详细",
        r"详细(?:说明|解释|回答|一点)|\b(?:detailed answers?|in detail)\b",
    ),
    ("语气", "口语化", r"口语化|更口语|口语风格|conversational(?: tone)?"),
    ("语气", "学术严谨", r"学术(?:化|风格|语气|严谨)|academic (?:style|tone)"),
    (
        "格式",
        "分点列出",
        r"分点(?:说明|列出|写|回答)|项目符号|bullet(?:ed)? (?:points?|lists?)",
    ),
    ("公式", "使用 LaTeX", r"用\s*LaTeX|以\s*LaTeX|公式.{0,6}LaTeX|(?:use|in) LaTeX"),
    (
        "举例",
        "给出具体例子",
        r"给(?:出)?(?:一个)?具体(?:例子|示例)|include (?:a )?concrete example",
    ),
]
_Q = r'["“”「」『』‘’《》\x27\x60]'
_WORD = r'([^"“”「」『』‘’《》\x27\x60]{1,80})'
_MAPPING = r"(?:统一|都|一律|应|要|请|以后|首选)*\s*(?:翻译成|翻译为|译[成为作]|称[为作]|叫[做作]|改[为成]|写[为成作]|替换[成为]|表述为|记作|→|->|=>)"
_PAIR = _rx(
    _Q
    + _WORD
    + _Q
    + r"\s*(?:"
    + _MAPPING
    + r"|用|as|to|with|instead of|rather than|而不是|代替)\s*"
    + _Q
    + _WORD
    + _Q
)
_PLAIN = _rx(
    r"(?:将|把|术语|名词|(?:^|[，,：:])(?:以后|今后|默认|请|统一|一律)*(?:将|把)?)\s*"
    + _Q
    + r"?([a-zA-Z][\w.+()/-]*?(?: [\w.+()/-]+?){0,5}?|[\u4e00-\u9fff]{1,28}?)"
    + _Q
    + r"?\s*"
    + _MAPPING
    + r"\s*"
    + _Q
    + r"?([\w.+()/ -]{1,72})"
)
_EN = _rx(
    r"\b(?:translate|refer to|render|replace|call|write)\s+([\w.+()/ -]{1,70}?)\s+(?:as|with|instead of|rather than|to)\s+([\w.+()/ -]{1,70})"
)
_CHOICE = _rx(
    r"\b(?:use|prefer)\s+([\w.+()/ -]{1,70}?)\s+(?:instead of|rather than|over)\s+([\w.+()/ -]{1,70})"
)
_LINK = _rx(
    r"译|称|代替|而非|叫|替换|指代|记作|叫法|术语|写作|写成|改为|统一|→|->|=>|\b(?:translate|refer to|replace|render|call|instead of|rather than|term|glossary)\b"
)
_NEG = _rx(
    r"不再|别用|不用|不要|不喜欢|不希望|避免|无需|不必|禁止|\b(?:never|avoid|not|don.t|no longer|stop)\b"
)


def _name(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def _canonical(kind, s):
    # Pa, pA, x² and x2 may refer to different scientific quantities.
    return (
        " ".join(unicodedata.normalize("NFC", s).split())
        if kind == "term"
        else _name(s)
    )


def _bounded(s, n):
    return (
        isinstance(s, str)
        and bool(s.strip())
        and len(s) <= n
        and not re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", s)
    )


def _language(text):
    return next(
        (name for name, pat in _LANGS if re.search(pat, text, re.IGNORECASE)), ""
    )


_QUOTED = _rx(
    r'["“「‘\x60《『][^"”」’\x60》』]*["”」’\x60》』]|(?<!\w)\x27[^\x27]*\x27(?!\w)'
)
_LANGUAGE_TOKEN = "(?:" + "|".join(x[1] for x in _LANGS) + ")"
_ANSWER = _rx(
    r"回复|问题|回答|提问|答复|作答|所有输出|\b(?:answers?|questions?|responses?|replies|reply|respond)\b"
)
_REVISION = _rx(
    r"修订|改写|修改后的文字|修改稿|\b(?:revis(?:e|ions?|ed|ing)|rewrite|edits?)\b"
)
_OUTPUT_PATTERN = _rx(
    r"(?:\b(?:answer|respond|reply|write|output|speak|revise|rewrite)(?:s|ing)?\s+(?:only |always )?(?:in )?"
    r"|(?:回答|回复|输出|修订|改写)(?:一律|都|默认)?(?:使用|用|以))\s*"
    + _LANGUAGE_TOKEN
    + r"|"
    + _LANGUAGE_TOKEN
    + r"\s*(?:来)?(?:回答|输出|回复|作答|答复|修订|改写|解释|说明)"
)
# Bare language names are often the subject of the question. Only accept
# short directives or an explicit output verb, even when the model proposes one.
_LANGUAGE_REQUEST = _rx(
    r"(?:用|说|默认|偏好|喜欢|回答语言[是为]?|修订语言[是为]?|\b(?:use|prefer|always)\s+|"
    r"^(?:please )?in\s+|\b(?:answers?|responses?|replies|output|revisions?|edits?|revision text)\s+(?:(?:should|must) be )?in\s+)\s*"
    + _LANGUAGE_TOKEN
    + r"(?:即可|为主|就好|\s+please|\s+for (?:all )?(?:answers?|responses?|replies|revisions?|edits?))?\s*$"
)
_NON_OUTPUT = _rx(
    r"译|术语|怎么说|区别|双语|中英对照|\b(?:translat\w*|terms?|bilingual|switch between)\b"
)


def _language_preferences(clauses, revision):
    """Resolve the answer and revision languages independently."""
    outputs = {}
    for clause in clauses:
        if _NON_OUTPUT.search(clause) or _NEG.search(clause):
            continue
        # Preserve a shared target ("answers and revisions in Mandarin"),
        # but split separate instructions ("answer in Chinese and revise in English").
        for part in re.split(
            r"\band\s+(?=(?:revise|rewrite|answer|reply|respond)\s)",
            clause,
            flags=re.IGNORECASE,
        ):
            if re.search(
                _LANGUAGE_TOKEN + r"\s*(?:and|or|和|或|、)\s*" + _LANGUAGE_TOKEN,
                part,
                re.IGNORECASE,
            ):
                continue
            languages = {_language(m.group()) for m in _OUTPUT_PATTERN.finditer(part)}
            if not languages and _LANGUAGE_REQUEST.search(part):
                languages = {
                    _language(m.group())
                    for m in re.finditer(_LANGUAGE_TOKEN, part, re.IGNORECASE)
                }
            if len(languages) != 1:
                continue
            language = languages.pop()
            answer = bool(_ANSWER.search(part))
            revise = bool(_REVISION.search(part))
            if not (answer or revise):
                revise = revision
                answer = not revision
            for key, applies in (("回答语言", answer), ("修订语言", revise)):
                if applies:
                    outputs.setdefault(key, {})[language] = clause
    for key, matches in outputs.items():
        if len(matches) == 1:
            language, evidence = next(iter(matches.items()))
            yield key, language, evidence


def _signals(message, model=()):
    revision = message.strip().startswith("Revise:")
    msg = message.strip().removeprefix("Revise:").strip()
    if (
        _META.search(msg)
        or "\x60" * 3 in msg
        or re.search(r"^\s*>", msg, re.MULTILINE)
        or broad_instruction(msg)
        or _TEMP.search(msg)
    ):
        return []
    if any(
        re.search(
            r"[。；;!?！？\n]|(?:以后|默认|always|remember|从今)",
            q.group(),
            re.IGNORECASE,
        )
        for q in _QUOTED.finditer(msg)
    ):
        return []
    segments = re.split(r"[。；;\n!?！？]+|(?<=\.)\s+", msg)
    observations = {}
    model = model if isinstance(model, list) else []
    for sentence in segments:
        s = sentence.strip().strip(".")
        if not s or len(s) > 440:
            continue
        visible = _QUOTED.sub(" ", s)
        if re.search(
            r"假如|能否记住|是否|为什么|怎么会|(?:他|她|老师|原文|作者)说|\b(?:why do|why are|why is|if i|they said|he said|she said|what if|would it|is it|does it)\b",
            visible,
            re.IGNORECASE,
        ):
            continue
        explicit = bool(_ALWAYS.search(visible))
        if re.search(
            r"(?:原文|幻灯片|材料|图中|文中|上面|文献|论文)(?:写|说|中|里|显示|提到)|\b(?:it says|says that|slide says|document reads|text says|the author)\b",
            visible,
            re.IGNORECASE,
        ):
            continue
        if re.search(r"→|->|=>", visible) and not re.search(
            r"术语|称呼|词表|对照|翻译|词汇|译法|写法|glossary|terminology|translate|use the term",
            visible,
            re.IGNORECASE,
        ):
            continue

        def emit(kind, key, val, proof, *, explicit=explicit, context=visible):
            if not (
                _bounded(key, 80 if kind == "term" else 40)
                and _bounded(val, 80 if kind == "term" else 180)
            ):
                return
            key = key.strip()
            val = val.strip()
            if (
                _canonical(kind, key) == _canonical(kind, val)
                or _META.search(key + " " + val)
                or any(c in key + val for c in "{}<>")
            ):
                return
            scope = (
                "document"
                if _DOC.search(context)
                else "global"
                if _GLOBAL.search(context) or kind == "style"
                else "document"
            )
            slot = (scope, kind, _canonical(kind, key))
            if slot in observations and observations[slot]["explicit"] and not explicit:
                return
            observations[slot] = {
                "scope": scope,
                "kind": kind,
                "key": key,
                "value": val,
                "explicit": explicit,
                "evidence": proof.strip()[:160],
            }

        clauses = re.split(r"[，,]", s)
        styles = []
        parsed_terms = False
        for clause in clauses:
            term = (
                _PAIR.search(clause)
                or _PLAIN.search(clause)
                or _EN.search(clause)
                or _CHOICE.search(clause)
            )
            if not term:
                styles.append(_QUOTED.sub(" ", clause))
                continue
            parsed_terms = True
            unquoted = _QUOTED.sub(" ", clause)
            if term.re in (_EN, _CHOICE) and not term.re.search(unquoted):
                continue
            if term.re is _PLAIN and not re.search(_MAPPING, unquoted):
                continue
            if (
                term.re is _PAIR
                and re.search(r"\b(as|to|with)\b", term.group(), re.IGNORECASE)
                and not _LINK.search(unquoted)
            ):
                continue
            k, v = term.groups()
            if re.search(
                r"instead of|rather than|而不是|代替|\bover\b",
                term.group(),
                re.IGNORECASE,
            ):
                k, v = v, k
            if _NEG.search(clause) or re.search(
                r"^(?:请|统一|以后|用|把|我|将|全部)", k
            ):
                continue
            if re.search(
                r"(?:回答|说明|例子|公式|口语化|简洁|即可|谢谢|并且|一下|为例|这段|段落)|\b(?:answers?|responses?|me|my|this|that|all|the|it|every|example|english|chinese|mandarin|latex)\b",
                k + " " + v,
                re.IGNORECASE,
            ):
                continue
            emit("term", k, v, clause)
        text = "，".join(styles)
        matched = set()
        for key, language, evidence in _language_preferences(styles, revision):
            emit("style", key, language, evidence)
        if not _NEG.search(text) and (
            explicit
            or re.search(
                r"请|更|希望|一点|用|要|写|先|改为|简洁|简短|口语化|分点|\b(?:please|use|keep|be|more|give|start|write|in|make|include)\b",
                text,
                re.IGNORECASE,
            )
        ):
            for key, value, pattern in _STYLES:
                m = re.search(pattern, text, re.IGNORECASE)
                if key not in matched and m:
                    emit(
                        "style",
                        key,
                        value,
                        next((c for c in clauses if m.group() in c), s),
                    )
                    matched.add(key)
        for x in model[:12]:
            if not isinstance(x, dict):
                continue
            kind, key, v, e = (x.get(n) for n in ("kind", "key", "value", "evidence"))
            if not all(_bounded(y, 210) for y in [key, v, e]):
                continue
            e = e.strip("。；;!?！？. \n")
            if not e or e not in sentence or v not in e:
                continue
            if (
                kind == "term"
                and key in e
                and not parsed_terms
                and not _NEG.search(visible)
            ):
                if len(key) < 2 or not _LINK.search(_QUOTED.sub(" ", e)):
                    continue
                emit(kind, key, v, e)
            elif (
                kind == "style"
                and key in _STYLE_KEYS
                and key not in matched
                and v in visible
            ):
                if _NEG.search(visible) and not _NEG.search(v):
                    continue
                emit(kind, key, v, e)
    return list(observations.values())[:10]


def _slot(x):
    return (x["scope"], x["kind"], _canonical(x["kind"], x["key"]))


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _token(x):
    return _digest(*_slot(x), _canonical(x["kind"], x["value"]))


_clock_lock = threading.Lock()
_last_stamp = datetime.min.replace(tzinfo=timezone.utc)


def _now():
    # Windows can return the same wall time for distinct submissions. Keep their
    # order even when the later model response arrives first.
    global _last_stamp
    with _clock_lock:
        now = datetime.now(timezone.utc)
        if now <= _last_stamp:
            now = _last_stamp + timedelta(microseconds=1)
        _last_stamp = now
        return now.isoformat(timespec="microseconds")


class Preferences:
    def __init__(self, path, document):
        self.path = Path(path)
        self.doc = document
        self.lockfile = self.path.with_suffix(".lock")

    def validate(self, data):
        def check(items, scope, pending=False):
            if not isinstance(items, list):
                raise TypeError()
            for x in items:
                if (
                    not isinstance(x, dict)
                    or x["scope"] not in ("document", "global")
                    or (scope and x["scope"] != scope)
                ):
                    raise ValueError()
                if (
                    x["kind"] not in ("term", "style")
                    or not _bounded(x["key"], 80)
                    or not _bounded(x["value"], 180)
                ):
                    raise ValueError()
                if (
                    not _bounded(x["updated"], 48)
                    or type(x["count"]) is not int
                    or x["count"] < 1
                    or not isinstance(x["evidence"], str)
                ):
                    raise ValueError()
                if not pending and (
                    not _bounded(x["id"], 64)
                    or x["source"] not in ("manual", "explicit", "repeated")
                ):
                    raise ValueError()

        check(data["global"], "global")
        if not isinstance(data.get("barrier", ""), str):
            raise TypeError()
        if type(data.get("barrier_rev", 0)) is not int:
            raise TypeError()
        for d in data["documents"].values():
            if (
                not isinstance(d["ignored"], list)
                or not all(_bounded(key, 64) for key in d["ignored"])
                or type(d["imported"]) is not bool
            ):
                raise ValueError()
            check(d["items"], "document")
            check(d["pending"], None, True)

    @contextmanager
    def locked(self):
        # Advisory lock serializes readers sharing one global preferences file.
        with self.lockfile.open("a+b") as f:
            with exclusive_lock(f):
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    if (
                        type(data["format"]) is not int
                        or data["format"] != 1
                        or type(data["rev"]) is not int
                        or type(data["enabled"]) is not bool
                    ):
                        raise ValueError()
                    if not isinstance(data["global"], list) or not isinstance(
                        data["documents"], dict
                    ):
                        raise TypeError()
                    self.validate(data)
                except FileNotFoundError:
                    data = {
                        "format": 1,
                        "rev": 0,
                        "enabled": True,
                        "global": [],
                        "documents": {},
                        "barrier": "",
                    }
                except (TypeError, KeyError, ValueError):
                    raise ReaderError(
                        "偏好文件格式不正确，已保留原文件。请检查 preferences.json。"
                    )
                d = data["documents"].setdefault(
                    self.doc,
                    {"items": [], "pending": [], "ignored": [], "imported": False},
                )
                before = copy.deepcopy(data)
                yield data, d
                if data != before:
                    data["rev"] += 1
                    tmp = None
                    try:
                        with tempfile.NamedTemporaryFile(
                            mode="w",
                            encoding="utf-8",
                            dir=self.path.parent,
                            delete=False,
                            prefix=".prefs-",
                        ) as out:
                            tmp = Path(out.name)
                            json.dump(data, out, ensure_ascii=False, indent=2)
                            out.flush()
                            os.fsync(out.fileno())
                        os.replace(tmp, self.path)
                    finally:
                        if tmp is not None and tmp.exists():
                            tmp.unlink()

    def state(self):
        with self.locked() as (data, d):
            return {
                "enabled": data["enabled"],
                "rev": data["rev"],
                "items": data["global"] + d["items"],
                "pending": d["pending"],
            }

    @staticmethod
    def active(state):
        effective = {}
        for pref in state["items"]:
            effective[_slot(pref)[1:]] = {
                k: pref[k] for k in ("kind", "scope", "key", "value")
            }
        return list(effective.values())

    def manual(self, raw):
        with self.locked() as (data, d):
            if type(raw.get("rev")) is not int or raw.get("rev") != data["rev"]:
                raise ReaderError("偏好已更新，请核对后重试。")
            now = _now()
            action = raw.get("op")
            if action == "toggle" and type(raw.get("enabled")) is bool:
                data["enabled"] = raw["enabled"]
                data["barrier"] = now
                data["barrier_rev"] = data["rev"] + 1
                return
            x = raw.get("item", {})
            if not isinstance(x, dict):
                raise ReaderError("无效的偏好条目。")
            key = raw.get("id") if action == "remove" else x.get("id")
            old = next((p for p in data["global"] + d["items"] if p["id"] == key), None)
            if key and not old:
                raise ReaderError("这条偏好已不存在。")
            if action == "remove" and not old:
                raise ValueError()
            if action not in ("put", "remove", "dismiss"):
                raise ValueError()
            if action != "remove":
                y = {k: x.get(k) for k in ("kind", "key", "value", "scope")}
                if y["scope"] not in ("document", "global") or y["kind"] not in (
                    "term",
                    "style",
                ):
                    raise ValueError()
                term = y["kind"] == "term"
                for field, limit in [
                    ("key", 80 if term else 40),
                    ("value", 80 if term else 180),
                ]:
                    if not _bounded(y[field], limit):
                        raise ReaderError("请使用指定长度内的单行文字。")
                    y[field] = y[field].strip()
                if action == "dismiss":
                    if not any(_token(p) == _token(y) for p in d["pending"]):
                        raise ReaderError("此候选已变化。")
                    d["ignored"].append(_token(y))
                    d["pending"] = [p for p in d["pending"] if _token(p) != _token(y)]
                    return
            if old:
                arr = data["global"] if old["scope"] == "global" else d["items"]
                arr.remove(old)
                d["ignored"].append(_token(old))
                d["pending"] = [p for p in d["pending"] if _slot(p) != _slot(old)]
                data["barrier"] = now
                data["barrier_rev"] = data["rev"] + 1
            if action == "put":
                arr = data["global"] if y["scope"] == "global" else d["items"]
                collision = next((p for p in arr if _slot(p) == _slot(y)), None)
                adopting = any(_token(p) == _token(y) for p in d["pending"])
                if collision:
                    if not adopting or collision["source"] != "repeated":
                        raise ReaderError("这个范围内已有同名偏好，请编辑现有条目。")
                    arr.remove(collision)
                if len(arr) >= 80:
                    raise ReaderError("此范围已保存 80 条偏好，请先整理。")
                arr.append(
                    dict(
                        y,
                        id=key or uuid.uuid4().hex,
                        updated=now,
                        source="manual",
                        count=1,
                        evidence="",
                    )
                )
                d["pending"] = [p for p in d["pending"] if _slot(p) != _slot(y)]
                d["ignored"] = [h for h in d["ignored"] if h != _token(y)]

    def _merge(self, data, d, candidates, stamp, submitted_rev=None):
        if not data["enabled"]:
            return
        # Live requests carry a snapshot revision shared by all reader processes.
        # Historical imports and older clients only have a timestamp.
        if submitted_rev is not None and "barrier_rev" in data:
            if submitted_rev < data["barrier_rev"]:
                return
        elif stamp <= data.get("barrier", ""):
            return
        for c in candidates:
            arr = data["global"] if c["scope"] == "global" else d["items"]
            old = next((p for p in arr if _slot(p) == _slot(c)), None)
            if old:
                if old["source"] == "manual":
                    continue
                if old["updated"] > stamp and (
                    old["source"] == "explicit" or not c["explicit"]
                ):
                    continue
                if not c["explicit"] and old["source"] == "explicit":
                    continue
                if not c["explicit"] and _token(old) == _token(c):
                    d["pending"] = [
                        p
                        for p in d["pending"]
                        if _slot(p) != _slot(c) or p["updated"] > stamp
                    ]
                    continue
            if not c["explicit"] and _token(c) in d["ignored"]:
                continue
            if not old and len(arr) >= 80:
                continue
            match = next((p for p in d["pending"] if _slot(p) == _slot(c)), None)
            if (
                not c["explicit"]
                and match
                and match["updated"] > stamp
                and _token(match) != _token(c)
            ):
                continue
            y = {k: c[k] for k in ("kind", "scope", "key", "value", "evidence")}
            count = 1
            stamp_for_group = stamp
            if match:
                d["pending"].remove(match)
                if _token(match) == _token(c):
                    count = match["count"] + 1
                    if not c["explicit"]:
                        stamp_for_group = max(stamp, match["updated"])
            if not c["explicit"] and count < 3:
                d["pending"].append(
                    dict(
                        y,
                        count=count,
                        updated=max(stamp, match["updated"] if match else ""),
                    )
                )
                d["pending"] = d["pending"][-60:]
                continue
            if old:
                arr.remove(old)
            arr.append(
                dict(
                    y,
                    id=old["id"] if old else uuid.uuid4().hex,
                    updated=stamp_for_group,
                    source="explicit" if c["explicit"] else "repeated",
                    count=count,
                )
            )

    def import_history(self, history):
        # One local pass for upgrades. Never replay existing messages to a model.
        with self.locked() as (data, d):
            if d["imported"]:
                return
            seen = set()
            for item in sorted(
                history, key=lambda h: h["request"].get("sent", h["time"])
            ):
                req = item["request"]
                if req.get("direct"):
                    continue
                msg = req["message"]
                if req.get("job"):
                    if req["job"] in seen:
                        continue
                    seen.add(req["job"])
                stamp = (
                    datetime.fromisoformat(req.get("sent", item["time"]))
                    .astimezone(timezone.utc)
                    .isoformat(timespec="microseconds")
                )
                self._merge(data, d, _signals(msg), stamp)
            d["imported"] = True

    def learn(self, request, proposals, stamp, *, submitted_rev=None):
        if request.get("direct"):
            return
        candidates = _signals(request["message"], proposals)
        if candidates:
            with self.locked() as (data, d):
                self._merge(data, d, candidates, stamp, submitted_rev)
