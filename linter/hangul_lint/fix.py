"""자동 수정 적용.

- 고칠 답이 하나뿐이고 엔진이 fixable로 판정한 것만 고친다.
- 겹치는 수정은 앞의 것(같으면 긴 것)만 남긴다.
- 오른쪽부터 적용하고 바꾸기 직전에 원문 조각이 그대로인지 확인한다.
"""

from __future__ import annotations

from .document import Finding


def apply_fixes(src: str, findings: list[Finding], include_warnings: bool = False) -> tuple[str, list[Finding]]:
    cands = [
        f for f in findings
        if f.fixable and f.new is not None and f.scope == "span" and (include_warnings or f.level == "error")
    ]
    cands.sort(key=lambda f: (f.start, -(f.end - f.start)))
    chosen: list[Finding] = []
    last_end = -1
    for f in cands:
        if f.start < last_end:
            continue
        chosen.append(f)
        last_end = max(f.end, f.start + 1)
    out = src
    applied: list[Finding] = []
    for f in reversed(chosen):
        if out[f.start : f.end] != f.old:
            continue
        if f.new == f.old:
            continue
        out = out[: f.start] + f.new + out[f.end :]
        applied.append(f)
    applied.reverse()
    return out, applied
