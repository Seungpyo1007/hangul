"""오프셋을 보존하는 마크다운 마스킹.

규칙은 마스킹한 글을 본다. 검사하지 않을 구간(코드 블록, URL, 링크 주소, HTML 등)은
글자를 지우지 않고 사용 영역 문자로 덮어쓴다. 그래서 마스킹한 글은 원문과 길이가 같고
줄 위치도 같다. 찾은 위치를 그대로 원문 위치로 쓸 수 있다.

- 인라인 코드는 CODE 문자로 덮고 내용은 `code_spans`에 따로 둔다. 바로 뒤에 붙은 조사는
  조사 규칙이 검사한다(`config.yaml`을 → 받침 판정은 yaml로 한다).
- 그 밖의 검사 제외 구간은 MASK 문자로 덮는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MASK = ""  # 검사하지 않는 구간
CODE = ""  # 인라인 코드 자리

# ---------------------------------------------------------------- 블록 패턴
FENCE_OPEN = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r"^[ ]{0,3}(#{1,6})(?:[ \t]+|$)")
LIST_ITEM = re.compile(r"^([ \t]*)([-*+]|\d{1,9}[.)])([ \t]+)(\[[ xX]\][ \t]+)?")
QUOTE = re.compile(r"^(?:[ ]{0,3}>[ ]?)+")
THEMATIC = re.compile(r"^[ ]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
SETEXT_EQ = re.compile(r"^[ ]{0,3}=+[ \t]*$")
SETEXT = re.compile(r"^[ ]{0,3}(=+|-+)[ \t]*$")
REFDEF = re.compile(r"^[ ]{0,3}\[[^\]\n]+\]:[ \t]+\S.*$")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
DIRECTIVE = re.compile(
    r"<!--\s*hangul-(disable-next-line|disable-line|disable|enable)\b([^>]*?)-->", re.DOTALL
)

# ---------------------------------------------------------------- 인라인 패턴
CODE_SPAN = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
IMAGE = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)")
LINK_TARGET = re.compile(r"(?<=\])\([^)\n]*\)")
REF_LINK = re.compile(r"(?<=\])\[[^\]\n]*\]")
AUTOLINK = re.compile(r"<(?:https?|ftp|mailto):[^>\s]+>")
BARE_URL = re.compile(r"(?:https?|ftp)://[^\s<>()\[\]\"'ㄱ-ㆎ가-힣]+")
WWW_URL = re.compile(r"(?<![\w.])www\.[A-Za-z0-9.-]+(?:/[^\s<>()\[\]\"'ㄱ-ㆎ가-힣]*)?")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FOOTNOTE_REF = re.compile(r"\[\^[^\]\s]+\]")
HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>\n]*)?/?>")
SHORTCODE = re.compile(r"\{\{[<%].*?[%>]\}\}|\{%.*?%\}|\{\{.*?\}\}")

# 인용 구간(자동 수정 금지). 출처: humanize-korean scripts/lexical_layer.py `_QUOTE_RE` (MIT)
QUOTE_SPAN = re.compile(
    r'"[^"\n]{1,200}"|“[^”\n]{1,200}”|‘[^’\n]{1,200}’|「[^」\n]{1,200}」|『[^』\n]{1,200}』'
    r"|(?<![A-Za-z0-9])'[^'\n]{1,200}'(?![A-Za-z0-9])"
)

TEXT_KINDS = {"heading", "list", "listcont", "quote", "table", "para"}


@dataclass
class Line:
    no: int  # 1부터
    start: int
    end: int  # 줄바꿈 제외
    kind: str = "para"
    indent: int = 0
    content_start: int = 0  # 목록 표지·제목 기호·인용 표지 다음 위치
    item: int = -1  # 이 줄이 속한 목록 항목의 첫 줄 번호(0부터), 없으면 -1
    level: int = 0  # 제목 수준(1~6)


@dataclass
class Disabled:
    start: int
    end: int
    rules: frozenset[str] | None  # None이면 모든 규칙


@dataclass
class MaskedDoc:
    src: str
    text: str
    lines: list[Line]
    code_spans: dict[int, str] = field(default_factory=dict)  # 끝 위치 → 코드 내용
    disabled: list[Disabled] = field(default_factory=list)
    quotes: list[tuple[int, int]] = field(default_factory=list)


def _line_ranges(text: str) -> list[tuple[int, int]]:
    out, pos = [], 0
    for part in text.split("\n"):
        out.append((pos, pos + len(part)))
        pos += len(part) + 1
    return out


def _mask_range(buf: list[str], a: int, b: int, ch: str = MASK) -> None:
    for i in range(a, b):
        if buf[i] != "\n":
            buf[i] = ch


def _indent_width(s: str) -> int:
    w = 0
    for c in s:
        if c == " ":
            w += 1
        elif c == "\t":
            w += 4 - (w % 4)
        else:
            break
    return w


_RULE_ID = re.compile(r"R\d+(?:\.[A-Za-z][\w-]*)?")


def _parse_rules(arg: str) -> frozenset[str] | None:
    """규칙 ID 목록. 뒤에 붙은 설명('-- 설명', ': 설명')은 무시한다. ID가 없으면 None(모든 규칙)."""
    head = re.split(r"\s--\s|:", arg, maxsplit=1)[0]
    ids = [r.upper() if "." not in r else r[0].upper() + r[1:] for r in re.split(r"[\s,]+", head.strip())
           if _RULE_ID.fullmatch(r, 0) or _RULE_ID.fullmatch(r.upper())]
    return frozenset(ids) if ids else None


def _is_table_delim(s: str) -> bool:
    t = s.strip()
    return bool(t) and "-" in t and "|" in t and set(t) <= set("|:- \t")


def mask_markdown(src: str) -> MaskedDoc:
    buf = list(src)
    ranges = _line_ranges(src)
    lines = [Line(no=i + 1, start=a, end=b) for i, (a, b) in enumerate(ranges)]
    n = len(lines)

    def raw(i: int) -> str:
        return src[lines[i].start : lines[i].end]

    def cur(i: int) -> str:
        return "".join(buf[lines[i].start : lines[i].end])

    # 1) front matter
    first = 0
    if n and raw(0).strip() in ("---", "+++"):
        delim = raw(0).strip()
        for j in range(1, n):
            if raw(j).strip() == delim:
                for k in range(0, j + 1):
                    lines[k].kind = "front"
                    _mask_range(buf, lines[k].start, lines[k].end)
                first = j + 1
                break

    # 2) 펜스 코드 블록
    i = first
    while i < n:
        m = FENCE_OPEN.match(raw(i))
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            close = re.compile(r"^[ \t]*" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}[ \t]*$")
            j = i + 1
            while j < n and not close.match(raw(j)):
                j += 1
            end = min(j, n - 1)
            for k in range(i, end + 1):
                lines[k].kind = "code"
                _mask_range(buf, lines[k].start, lines[k].end)
            i = end + 1
            continue
        i += 1

    # 3) HTML 주석과 hangul-disable 지시문 (코드 블록 밖, 인라인 코드 밖)
    disabled: list[Disabled] = []
    open_disable: tuple[int, frozenset[str] | None] | None = None
    probe = list(buf)
    for ln in lines:
        if ln.kind in ("code", "front"):
            continue
        seg = "".join(probe[ln.start : ln.end])
        for m in CODE_SPAN.finditer(seg):
            _mask_range(probe, ln.start + m.start(), ln.start + m.end(), CODE)
    text_now = "".join(probe)
    for cm in COMMENT.finditer(text_now):
        body = src[cm.start() : cm.end()]
        dm = DIRECTIVE.fullmatch(body)
        if dm:
            kind, arg = dm.group(1), dm.group(2)
            rules = _parse_rules(arg)
            line_idx = _line_of(ranges, cm.start())
            if kind == "disable":
                open_disable = (cm.end(), rules)
            elif kind == "enable" and open_disable is not None:
                disabled.append(Disabled(open_disable[0], cm.start(), open_disable[1]))
                open_disable = None
            elif kind == "disable-line":
                disabled.append(Disabled(lines[line_idx].start, lines[line_idx].end, rules))
            elif kind == "disable-next-line":
                end_idx = _line_of(ranges, cm.end())
                if end_idx + 1 < n:
                    nl = lines[end_idx + 1]
                    disabled.append(Disabled(nl.start, nl.end, rules))
        _mask_range(buf, cm.start(), cm.end())
    if open_disable is not None:
        disabled.append(Disabled(open_disable[0], len(src), open_disable[1]))

    # 4) 줄 종류
    prev_blank = True
    in_list = False
    in_table = False
    in_icode = False
    cur_item = -1
    list_content_indent = 0
    for i in range(first, n):
        ln = lines[i]
        if ln.kind == "code":
            prev_blank = False
            in_table = False
            continue
        s = cur(i)
        st = s.strip()
        if not st or set(st) <= {MASK}:
            ln.kind = "blank" if not st else "html"
            prev_blank = True
            in_table = False
            continue
        width = _indent_width(s)
        ln.indent = width
        # 들여쓴 코드 블록 (목록 안이 아닐 때)
        if in_icode and width >= 4:
            ln.kind = "code"
            _mask_range(buf, ln.start, ln.end)
            prev_blank = False
            continue
        in_icode = False
        if width >= 4 and prev_blank and not in_list:
            in_icode = True
            ln.kind = "code"
            _mask_range(buf, ln.start, ln.end)
            prev_blank = False
            continue
        sm = SETEXT.match(s)
        if sm and i > first and not prev_blank and lines[i - 1].kind == "para":
            prev = lines[i - 1]
            prev.kind = "heading"
            prev.level = 1 if sm.group(1)[0] == "=" else 2
            ptxt = raw(i - 1)
            prev.content_start = prev.start + (len(ptxt) - len(ptxt.lstrip()))
            ln.kind = "rule"
            _mask_range(buf, ln.start, ln.end)
            prev_blank = False
            in_list = False
            in_table = False
            continue
        if THEMATIC.match(s) or SETEXT_EQ.match(s):
            ln.kind = "rule"
            _mask_range(buf, ln.start, ln.end)
            prev_blank = False
            in_list = False
            in_table = False
            continue
        if REFDEF.match(s):
            ln.kind = "refdef"
            _mask_range(buf, ln.start, ln.end)
            prev_blank = False
            continue
        hm = HEADING.match(s)
        if hm:
            ln.kind = "heading"
            ln.level = len(hm.group(1))
            ln.content_start = ln.start + hm.end()
            _mask_range(buf, ln.start, ln.start + hm.end())
            # 닫는 # 기호
            tail = re.search(r"[ \t]+#+[ \t]*$", s)
            if tail:
                _mask_range(buf, ln.start + tail.start(), ln.end)
            prev_blank = False
            in_list = False
            in_table = False
            continue
        if _is_table_delim(s) and i > first and lines[i - 1].kind in ("para", "table", "listcont"):
            ln.kind = "tabledelim"
            _mask_range(buf, ln.start, ln.end)
            prev = lines[i - 1]
            if prev.kind != "table":
                prev.kind = "table"
            in_table = True
            prev_blank = False
            continue
        if in_table and "|" in s:
            ln.kind = "table"
            prev_blank = False
            continue
        in_table = False
        lm = LIST_ITEM.match(s)
        if lm and not (in_list is False and prev_blank is False and lines[i - 1].kind == "para" and lm.group(2)[0].isdigit() and not lm.group(2).startswith("1")):
            ln.kind = "list"
            ln.indent = _indent_width(lm.group(1))
            ln.content_start = ln.start + lm.end()
            _mask_range(buf, ln.start + len(lm.group(1)), ln.start + lm.end())
            cur_item = i
            ln.item = i
            list_content_indent = len(s[: lm.end()].expandtabs(4))
            in_list = True
            prev_blank = False
            continue
        qm = QUOTE.match(s)
        if qm:
            ln.kind = "quote"
            ln.content_start = ln.start + qm.end()
            for k in range(ln.start, ln.start + qm.end()):
                if buf[k] == ">":
                    buf[k] = " "
            prev_blank = False
            continue
        if in_list and (not prev_blank or width >= max(2, list_content_indent - 1)):
            ln.kind = "listcont"
            ln.item = cur_item
            prev_blank = False
            continue
        ln.kind = "para"
        in_list = False
        prev_blank = False

    # 5) 인라인 마스킹
    code_spans: dict[int, str] = {}
    for ln in lines:
        if ln.kind not in TEXT_KINDS:
            continue
        a, b = ln.start, ln.end
        seg = "".join(buf[a:b])
        for m in CODE_SPAN.finditer(seg):
            content = m.group(2)
            if len(content) >= 2 and content[0] == " " and content[-1] == " " and content.strip():
                content = content[1:-1]
            _mask_range(buf, a + m.start(), a + m.end(), CODE)
            code_spans[a + m.end()] = content
        seg = "".join(buf[a:b])
        for rx in (IMAGE, AUTOLINK, SHORTCODE):
            for m in rx.finditer(seg):
                _mask_range(buf, a + m.start(), a + m.end())
        seg = "".join(buf[a:b])
        for rx in (LINK_TARGET, REF_LINK, BARE_URL, WWW_URL, EMAIL, FOOTNOTE_REF, HTML_TAG):
            for m in rx.finditer(seg):
                _mask_range(buf, a + m.start(), a + m.end())
            seg = "".join(buf[a:b])

    text = "".join(buf)
    quotes = []
    for ln in lines:
        if ln.kind not in TEXT_KINDS:
            continue
        for m in QUOTE_SPAN.finditer(text, ln.start, ln.end):
            quotes.append((m.start(), m.end()))
    return MaskedDoc(src=src, text=text, lines=lines, code_spans=code_spans, disabled=disabled, quotes=quotes)


def _line_of(ranges: list[tuple[int, int]], offset: int) -> int:
    lo, hi = 0, len(ranges) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if ranges[mid][0] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo
