"""일부러 틀린 명세 문서 하나로 검사·자동 수정을 끝까지 확인한다."""

from collections import Counter
from pathlib import Path

from conftest import fixed, lint

FIX = Path(__file__).parent / "fixtures"


def test_bad_spec_findings():
    src = (FIX / "bad_spec.md").read_text(encoding="utf-8")
    got = Counter(f.rule for f in lint(src))
    want = {
        "R1.loanword": 4,  # 푸쉬, 메세지, 컬럼, 따옴표 안 메세지(고치지 않음)
        "R1.saisiot": 2,  # 최대값, 재시도 회수
        "R1.spacing": 1,  # 안된다
        "R2.particle": 2,  # JSON를, `config.yaml`으로
        "R3.mixed": 1,  # 하여야 한다
        "R3.ambiguous": 1,  # 하도록 한다
        "R4.style": 1,  # 남깁니다
        "R5.mixed": 1,  # 유저
        "R6.double-passive": 1,
        "R6.ability": 1,
        "R6.have": 1,
        "R7.vague": 1,  # 적절히
    }
    assert dict(got) == want


def test_bad_spec_fix_matches_expected_and_is_idempotent():
    src = (FIX / "bad_spec.md").read_text(encoding="utf-8")
    want = (FIX / "bad_spec.fixed.md").read_text(encoding="utf-8")
    once = fixed(src)
    assert once == want
    assert fixed(once) == once
