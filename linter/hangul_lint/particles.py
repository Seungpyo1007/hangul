"""조사 형태 판정과 교체.

받침 분류(V=받침 없음, C=받침, R=ㄹ 받침)에 따라 조사 형태를 고른다.
- 양방향 짝: 을/를, 은/는, 이/가, 과/와, 이랑/랑, 으로/로. 어느 쪽으로 틀려도 오류다.
  'ㄹ' 받침 뒤에는 '로'를 쓴다(서울로).
- 한 방향 짝: 이나/나, 이라/라, 이며/며, 이다/다 … 받침 뒤에서 '이'가 빠진 경우만 오류다.
  받침 없는 말 뒤에서는 '이'가 있어도 된다(API이다, API다 모두 맞다).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Pair:
    name: str
    c: str  # 받침 뒤
    v: str  # 받침 없는 말 뒤
    r: str  # ㄹ 받침 뒤
    two_way: bool

    def expected(self, cls: str) -> str | None:
        if cls == "C":
            return self.c
        if cls == "R":
            return self.r
        if cls == "V":
            return self.v if self.two_way else None
        return None

    def wrong(self, form: str, cls: str) -> str | None:
        """form이 받침 분류 cls에 맞지 않으면 바른 형태를, 맞으면 None을 돌려준다."""
        if self.two_way:
            exp = self.expected(cls)
            return exp if exp is not None and exp != form else None
        if cls in ("C", "R") and form == self.v:
            return self.c
        return None


_B = r"(?=[^가-힣]|$)"  # 오른쪽 경계: 한글이 아닌 글자나 끝

# (짝, 조사 뒤에 붙을 수 있는 말)
_SPEC: tuple[tuple[Pair, str | None], ...] = (
    (Pair("eul", "을", "를", "을", True), ""),
    (Pair("eun", "은", "는", "은", True), ""),
    (Pair("i", "이", "가", "이", True), ""),
    (Pair("gwa", "과", "와", "과", True), "의|는|도|만"),
    (Pair("irang", "이랑", "랑", "이랑", True), "은|도|만|의"),
    (Pair("euro", "으로", "로", "로", True), "써|서|부터|는|도|만|의|라도|든지"),
    (Pair("ina", "이나", "나", "이나", False), ""),
    (Pair("ira", "이라", "라", "이라", False), "는|고|면|서|도"),
    (Pair("iran", "이란", "란", "이란", False), ""),
    (Pair("imyeo", "이며", "며", "이며", False), ""),
    (Pair("ida", "이다", "다", "이다", False), ""),
    (Pair("igo", "이고", "고", "이고", False), ""),
    (Pair("imyeon", "이면", "면", "이면", False), "서"),
    (Pair("ideun", "이든", "든", "이든", False), "지|가"),
    (Pair("iya", "이야", "야", "이야", False), ""),
    (Pair("ieoss", "이었", "였", "이었", False), None),  # 뒤에 어미가 온다(였다, 였고)
    (Pair("ieyo", "이에요", "예요", "이에요", False), ""),
)


def _compile() -> list[tuple[re.Pattern, Pair, str]]:
    out = []
    for pair, cont in _SPEC:
        for form in {pair.c, pair.v, pair.r}:
            if cont is None:
                rx = re.escape(form) + r"(?=[가-힣])"
            elif cont:
                rx = re.escape(form) + rf"(?=(?:{cont})?{_B})"
            else:
                rx = re.escape(form) + _B
            out.append((re.compile(rx), pair, form))
    out.sort(key=lambda t: -len(t[2]))
    return out


_PATTERNS = _compile()


def particle_at(text: str, pos: int) -> tuple[Pair, str] | None:
    """text[pos:]이 조사로 시작하면 (짝, 형태)를 돌려준다. 가장 긴 형태를 고른다."""
    if pos >= len(text):
        return None
    for rx, pair, form in _PATTERNS:
        if rx.match(text, pos):
            return pair, form
    return None


def adjust_after(text: str, pos: int, new_cls: str) -> tuple[int, str] | None:
    """앞말의 받침이 new_cls로 바뀔 때 pos의 조사도 바꿔야 하면 (조사 길이, 바른 형태)."""
    hit = particle_at(text, pos)
    if not hit:
        return None
    pair, form = hit
    fix = pair.wrong(form, new_cls)
    if fix is None:
        return None
    return len(form), fix
