"""R2 영문·코드 뒤 조사.

받침 판정 순서
1. 읽기 표(data/readings.tsv)를 먼저 본다. 읽기가 여럿이면 모두 같은 조사를 요구할 때만 검사한다.
2. 표에 없는 대문자 약어는 마지막 알파벳 이름으로 판정한다(L=ㄹ, M·N=받침, R·Z는 판정 안 함).
   이 경우는 확실하지 않으므로 경고로만 보고한다.
3. 괄호 풀이 '토큰(token)를'은 괄호 앞말에 맞춘다.

토큰은 마지막 조각만 본다: `config.yaml` → yaml, PostgreSQL → SQL, getUserId → Id.
숫자로 끝나면 읽는 법이 여럿이라 건너뛴다.
"""

from __future__ import annotations

import functools
import re

from ..data import builtin
from ..document import Document, Finding
from ..hangul import final_class, is_syllable
from ..markdown import CODE, MASK
from ..particles import particle_at

LETTER_NAME = {
    "A": "에이", "B": "비", "C": "시", "D": "디", "E": "이", "F": "에프", "G": "지", "H": "에이치",
    "I": "아이", "J": "제이", "K": "케이", "L": "엘", "M": "엠", "N": "엔", "O": "오", "P": "피",
    "Q": "큐", "S": "에스", "T": "티", "U": "유", "V": "브이", "W": "더블유", "X": "엑스", "Y": "와이",
}  # R(알·아르), Z(제트·지)는 읽는 법이 갈려 판정하지 않는다

SKIP_BACK = set("*_~\"'”’」』" + MASK)
TOKEN_CHAR = re.compile(r"[A-Za-z0-9._\-+#/:]")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
TRAIL_JUNK = re.compile(r"[^A-Za-z0-9가-힣+#]+$")


@functools.cache
def readings() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for row in builtin("readings.tsv"):
        out[row["token"].lower()] = tuple(r.strip() for r in row["reading"].split("|") if r.strip())
    return out


def resolve(token: str) -> tuple[tuple[str, ...], str, str] | None:
    """토큰의 받침 분류 후보, 읽기 설명, 근거('table'|'letters'|'hangul')."""
    rd = readings()

    def from_table(key: str):
        reads = rd.get(key.lower())
        if reads:
            return tuple(final_class(r[-1]) for r in reads), "·".join(reads), "table"
        return None

    t = token.strip()
    if not t:
        return None
    if is_syllable(t[-1]):
        return (final_class(t[-1]),), t[-1], "hangul"
    hit = from_table(t)
    if hit:
        return hit
    t = TRAIL_JUNK.sub("", t)
    if not t:
        return None
    if is_syllable(t[-1]):
        return (final_class(t[-1]),), t[-1], "hangul"
    hit = from_table(t)
    if hit:
        return hit
    if t[-1].isdigit():
        return None
    seg = re.split(r"[._/\-:\s]+", t)[-1]
    if not seg:
        return None
    hit = from_table(seg)
    if hit:
        return hit
    words = CAMEL.findall(seg)
    if not words or words[-1].isdigit():
        return None
    w = words[-1]
    hit = from_table(w)
    if hit:
        return hit
    # 가운데에 모음이 있는 약어는 낱말처럼 읽는 경우가 많아(NIC 닉, MAC 맥, RBAC 알백) 판정하지 않는다.
    # 모음으로 시작해 E로 끝나는 세 글자(ONE, USE, ACE)도 낱말로 읽는 경우가 많다
    if len(w) == 3 and w[0] in "AEIOU" and w[2] == "E":
        return None
    if w.isupper() and len(w) <= 5 and w[-1] in LETTER_NAME and not re.search(r"[AEIOU]", w[1:-1]):
        name = LETTER_NAME[w[-1]]
        return (final_class(name[-1]),), f"{w[-1]}={name}", "letters"
    return None


def _token_before(doc: Document, p: int) -> tuple[str, int] | None:
    """조사 시작 p 바로 앞의 말과 그 시작 위치. 영문, 인라인 코드, 링크 글자, 괄호 풀이 앞말만 다룬다."""
    text = doc.text
    line_start = doc.md.lines[doc.line_col(p)[0] - 1].start
    i = p - 1
    while i >= line_start and text[i] in SKIP_BACK:
        i -= 1
    if i < line_start:
        return None
    hangul_ok = False
    if text[i] == "]":  # 링크 글자 [ … ](주소)
        i -= 1
        while i >= line_start and text[i] in SKIP_BACK:
            i -= 1
        hangul_ok = True
    if i >= line_start and text[i] == ")":  # 괄호 풀이는 앞말에 맞춘다
        depth, j = 0, i
        while j >= line_start:
            if text[j] == ")":
                depth += 1
            elif text[j] == "(":
                depth -= 1
                if depth == 0:
                    break
            j -= 1
        if j < line_start or i - j > 80 or text[j + 1 : i].strip() in _PAREN_PART:
            return None
        i = j - 1
        if i >= line_start and text[i] == " ":
            i -= 1
        while i >= line_start and text[i] in SKIP_BACK:
            i -= 1
        hangul_ok = True
    if i < line_start:
        return None
    ch = text[i]
    if ch == CODE:
        content = doc.md.code_spans.get(i + 1)
        if content is None or _CODE_SKIP.search(content):
            return None
        j = i
        while j > line_start and text[j - 1] == CODE:
            j -= 1
        return content, j
    if is_syllable(ch):
        if not hangul_ok:
            return None
        j = i
        while j > line_start and is_syllable(text[j - 1]):
            j -= 1
        return text[j : i + 1], j
    if TOKEN_CHAR.match(ch):
        j = i
        while j > line_start and TOKEN_CHAR.match(text[j - 1]):
            j -= 1
        return text[j : i + 1], j
    return None


# 공백(명령어), 자리표시 <…>, 템플릿 {{…}}이 든 코드는 읽는 법이 정해지지 않는다
_CODE_SKIP = re.compile(r"\s|[<>{}]|\$\(")
# 괄호 안이 이 말뿐이면 괄호 풀이가 아니라 낱말의 일부다: 컨트롤러(들)은
_PAREN_PART = {"들", "s", "es"}

_CANDIDATE = re.compile(r"(?<![가-힣\s])[가-힣]")


def check(doc: Document, ctx) -> list[Finding]:
    text = doc.text
    out: list[Finding] = []
    for m in _CANDIDATE.finditer(text):
        p = m.start()
        if p == 0:
            continue
        hit = particle_at(text, p)
        if not hit:
            continue
        pair, form = hit
        tb = _token_before(doc, p)
        if not tb:
            continue
        token, _ = tb
        res = resolve(token)
        if not res:
            continue
        classes, reading, how = res
        verdicts = {pair.wrong(form, c) for c in classes}
        if len(verdicts) != 1:
            continue
        fix = verdicts.pop()
        if fix is None:
            continue
        shown = token if len(token) <= 30 else "…" + token[-29:]
        basis = f"'{shown}'" if how == "hangul" else f"'{shown}'[{reading}]"
        out.append(
            Finding(
                rule="R2.particle",
                level="warning" if how == "letters" else "error",
                start=p,
                end=p + len(form),
                message=f"앞말 {basis}에 맞는 조사는 '{fix}'",
                old=form,
                new=fix,
                fixable=how != "letters",
            )
        )
    return out
