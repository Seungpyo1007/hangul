"""한글 음절 유틸리티: 받침 판정, 음절 집합 생성."""

from __future__ import annotations

import re

SYL_FIRST = 0xAC00
SYL_LAST = 0xD7A3

# 중성 21자 (유니코드 순서)
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG_NONE = 0
JONG_RIEUL = 8  # ㄹ

HANGUL_RE = re.compile(r"[가-힣]")


def is_syllable(ch: str) -> bool:
    return len(ch) == 1 and SYL_FIRST <= ord(ch) <= SYL_LAST


def jong(ch: str) -> int:
    """종성 번호(0=없음, 8=ㄹ). 한글 음절이 아니면 -1."""
    if not is_syllable(ch):
        return -1
    return (ord(ch) - SYL_FIRST) % 28


def jung(ch: str) -> str:
    if not is_syllable(ch):
        return ""
    return JUNG[((ord(ch) - SYL_FIRST) // 28) % 21]


def final_class(ch: str) -> str | None:
    """조사 선택용 받침 분류. V=받침 없음, R=ㄹ 받침, C=그 밖의 받침."""
    j = jong(ch)
    if j < 0:
        return None
    if j == JONG_NONE:
        return "V"
    if j == JONG_RIEUL:
        return "R"
    return "C"


def add_jong(ch: str, j: int) -> str:
    """받침 없는 음절에 종성을 붙인다. 이미 받침이 있으면 그대로 돌려준다."""
    if not is_syllable(ch) or jong(ch) != JONG_NONE:
        return ch
    return chr(ord(ch) + j)


def has_hangul(text: str) -> bool:
    return HANGUL_RE.search(text) is not None


def count_syllables(text: str) -> int:
    return len(HANGUL_RE.findall(text))


def _syllables(pred) -> str:
    return "".join(chr(SYL_FIRST + c) for c in range(11172) if pred(c))


# 당위 '-아/어/여야' 앞에 오는 개음절(종성 없음, 중성 ㅏㅐㅓㅔㅕㅘㅙㅚㅝㅞ).
# 출처: humanize-korean scripts/verify_gates.py `_DEONTIC_STEM` (MIT)
OPEN_STEM = _syllables(
    lambda c: c % 28 == 0
    and JUNG[(c // 28) % 21] in {"ㅏ", "ㅐ", "ㅓ", "ㅔ", "ㅕ", "ㅘ", "ㅙ", "ㅚ", "ㅝ", "ㅞ"}
)

# 종성이 ㄹ인 음절 (할·될·볼·쓸…): '-ㄹ 수 있다', '-ㄹ 필요가 있다' 앞
RIEUL_FINAL = _syllables(lambda c: c % 28 == JONG_RIEUL)
