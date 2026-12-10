"""R6 번역투(정밀도 높은 것만).

- 이중 피동: '되어진다'→'된다', '보여진'→'보인' 등(오류, 자동 수정).
  어간 목록에 없는 '정하여진', '주어진', '이루어진', '알려진'은 바른 형태라 건드리지 않는다.
  목록 출처: humanize-korean metrics_v2.py _DOUBLE_PASSIVE_TOKENS(MIT). 단 '여지다' 계열은 뺐다.
- '~게 된다' 겹침: '삭제되게 된다'→'삭제된다'(경고).
- '하는 것이 가능하다'→'할 수 있다'(경고).
- '권한을 가진'→'권한이 있는'(경고).
- '여러/모든/각 ~들'→'들' 빼기(경고).
- '~에 있어서,'(경고, 제안만).
"""

from __future__ import annotations

import re

from ..document import Document, Finding
from ..hangul import add_jong, final_class, jong
from ..particles import adjust_after

# 이중 피동 어간 → (단일 피동 어간, 과거형)
DP_STEMS = {
    "되어": ("되", "되었"),
    "보여": ("보이", "보였"),
    "쓰여": ("쓰이", "쓰였"),
    "씌여": ("쓰이", "쓰였"),
    "잊혀": ("잊히", "잊혔"),
    "닫혀": ("닫히", "닫혔"),
    "열려": ("열리", "열렸"),
    "불려": ("불리", "불렸"),
    "놓여": ("놓이", "놓였"),
    "읽혀": ("읽히", "읽혔"),
    "담겨": ("담기", "담겼"),
    "나뉘어": ("나뉘", "나뉘었"),
    "잡혀": ("잡히", "잡혔"),
    "묻혀": ("묻히", "묻혔"),
    "짜여": ("짜이", "짜였"),
    "갇혀": ("갇히", "갇혔"),
    "찢겨": ("찢기", "찢겼"),
    "믿겨": ("믿기", "믿겼"),
}
_DP = re.compile(
    "(" + "|".join(sorted(DP_STEMS, key=len, reverse=True)) + ")"
    + r"(지(?=[고며면지게도기는다므나니])|진|질|집|졌|져)"
)
_JONG = {"진": 4, "질": 8, "집": 17}  # ㄴ, ㄹ, ㅂ


def _dp_fix(stem: str, tail: str) -> str:
    base, past = DP_STEMS[stem]
    if tail == "지":
        return base
    if tail in _JONG:
        return base[:-1] + add_jong(base[-1], _JONG[tail])
    if tail == "졌":
        return past
    # 져: 과거형에서 ㅆ을 뺀 '-어/여' 꼴(되어, 보여, 잊혀)
    last = past[-1]
    return past[:-1] + chr(ord(last) - jong(last))


_GE_DOEDA = re.compile(r"([가-힣]*(?:되게|[어아여와워해혀려겨춰뤄쳐펴뎌]지게))\s*(된다|됩니다|됨)")

_ABILITY = re.compile(r"([가-힣]+)는\s*것이\s*가능(하다|합니다|하며|하고|한|함|해야|하지|하게|하도록)")
_ABILITY_END = {
    "하다": "있다", "합니다": "있습니다", "하며": "있으며", "하고": "있고", "한": "있는", "함": "있음",
    "해야": "있어야", "하지": "있지", "하게": "있게", "하도록": "있도록",
}

_HAVE_NOUNS = "권한|역할|특성|속성|기능|능력|의미|장점|단점|책임|자격"
_HAVE = re.compile(
    rf"(?<![가-힣])({_HAVE_NOUNS})(을|를)\s*(가지고\s*있는|가지고\s*있다|가지고\s*있습니다|가진다|갖는다|가집니다|갖습니다|가진|가지는|갖는)"
)
_HAVE_END = {"있는": "있는", "있다": "있다", "있습니다": "있습니다", "가진다": "있다", "갖는다": "있다",
             "가집니다": "있습니다", "갖습니다": "있습니다", "가진": "있는", "가지는": "있는", "갖는": "있는"}

_PLURAL = re.compile(
    r"(?<![가-힣])(?:여러|모든|각|많은|다수의|몇몇|수많은|다양한)\s+(?:[가-힣A-Za-z0-9]+\s+){0,2}?([가-힣]+)(들)"
    r"(?=[이을은의과와도만에로]|\s|[.,;:!?)]|$)"
)

_EOP = re.compile(r"(?<=[가-힣])(에|에게)\s*있어(?:서)?(?=\s*,|\s+가장)")


def check(doc: Document, ctx) -> list[Finding]:
    text, src = doc.text, doc.src
    out: list[Finding] = []

    for m in _DP.finditer(text):
        new = _dp_fix(m.group(1), m.group(2))
        out.append(
            Finding(
                rule="R6.double-passive",
                level="error",
                start=m.start(),
                end=m.end(),
                message="이중 피동. 단일 피동이나 능동으로 쓴다",
                old=src[m.start() : m.end()],
                new=new,
                fixable=True,
            )
        )

    for m in _GE_DOEDA.finditer(text):
        word, end = m.group(1), m.group(2)
        pol = {"된다": 0, "됩니다": 1, "됨": 2}[end]
        if word.endswith("되게"):
            new = word[:-2] + ("된다", "됩니다", "됨")[pol]
        else:
            new = word[:-2] + ("진다", "집니다", "짐")[pol]
        out.append(
            Finding(
                rule="R6.ge-doeda",
                level="warning",
                start=m.start(),
                end=m.end(),
                message="'~게 된다'를 겹쳐 쓴 피동. 줄여 쓴다",
                old=src[m.start() : m.end()],
                new=new,
                fixable=True,
            )
        )

    for m in _ABILITY.finditer(text):
        stem, end = m.group(1), m.group(2)
        last = stem[-1]
        new = None
        if jong(last) == 0:  # 받침 없는 어간: 하→할, 보→볼, 만드→만들
            new = stem[:-1] + add_jong(last, 8) + " 수 " + _ABILITY_END[end]
        out.append(
            Finding(
                rule="R6.ability",
                level="warning",
                start=m.start(),
                end=m.end(),
                message="'~하는 것이 가능하다'는 번역투다. '~할 수 있다'로 쓴다",
                old=src[m.start() : m.end()],
                new=new,
                fixable=new is not None,
            )
        )

    for m in _HAVE.finditer(text):
        noun, verb = m.group(1), m.group(3)
        key = verb.split()[-1] if verb.startswith("가지고") else verb
        subj = "이" if final_class(noun[-1]) in ("C", "R") else "가"
        new = f"{noun}{subj} {_HAVE_END[key]}"
        out.append(
            Finding(
                rule="R6.have",
                level="warning",
                start=m.start(),
                end=m.end(),
                message="'~을 가진'은 번역투다(have). '~이 있는'으로 쓴다",
                old=src[m.start() : m.end()],
                new=new,
                fixable=True,
            )
        )

    for m in _PLURAL.finditer(text):
        noun = m.group(1)
        s, t = m.start(2), m.end(2)
        new_cls = final_class(noun[-1])
        adj = adjust_after(text, t, new_cls) if new_cls else None
        if adj:
            n, form = adj
            old, new, end = src[s : t + n], form, t + n
        else:
            old, new, end = src[s:t], "", t
        out.append(
            Finding(
                rule="R6.plural",
                level="warning",
                start=s,
                end=end,
                message="'여러·모든·각' 뒤의 '-들'은 겹친 복수다. '-들'을 뺀다",
                old=old,
                new=new,
                fixable=True,
            )
        )

    for m in _EOP.finditer(text):
        out.append(
            Finding(
                rule="R6.eseo",
                level="warning",
                start=m.start(),
                end=m.end(),
                message="'~에 있어서'는 번역투다. '~에서', '~할 때', '~에 대해' 가운데 뜻에 맞게 고른다",
                old=src[m.start() : m.end()],
            )
        )
    return out
