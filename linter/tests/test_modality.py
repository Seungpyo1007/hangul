from conftest import lint, pairs
from hangul_lint.rules.modality import suggest


def test_mixed_must_forms_flag_non_canonical():
    src = "서버는 서명을 검증해야 한다. 서버는 로그를 남기여야 한다. 서버는 값을 확인하여야 한다.\n"
    got = pairs(src, "R3.mixed")
    assert ("R3.mixed", "확인하여야 한다", "확인해야 한다") in got


def test_consistent_hayeoya_is_fine_outside_requirements():
    src = "서버는 값을 확인하여야 한다. 클라이언트는 값을 저장하여야 한다.\n"
    assert pairs(src, "R3") == []


def test_config_can_make_hayeoya_canonical():
    src = "값을 확인해야 한다. 값을 저장하여야 한다.\n"
    got = pairs(src, "R3.mixed", modality_form="hayeoya")
    assert got == [("R3.mixed", "확인해야 한다", "확인하여야 한다")]


def test_weak_form_flagged_in_requirement_section_only():
    body = "서버는 요청을 기록할 필요가 있다.\n"
    assert pairs("## 개요\n\n" + body, "R3") == []
    got = pairs("## 요구사항\n\n" + body, "R3")
    assert got == [("R3.mixed", "기록할 필요가 있다", "기록해야 한다")]


def test_ambiguous_only_in_requirement_scope():
    assert pairs("## 배경\n\n로그를 남기도록 한다.\n", "R3") == []
    assert pairs("- REQ-3: 로그를 남기도록 한다.\n", "R3")[0][0] == "R3.ambiguous"


def test_negatives_are_checked_first():
    src = "값을 바꾸지 않아도 된다. 값을 바꿔도 된다.\n"
    assert pairs(src, "R3") == []


def test_summary_note():
    res = lint("A를 해야 한다. B를 하여야 한다. C를 할 필요가 있다.\n", rules=["R3"])
    assert res  # 위치 있는 결과


def test_suggestions_keep_politeness():
    assert suggest("검증할 필요가 있습니다", "must.pilyo", "must.haeya") == "검증해야 합니다"
    assert suggest("검증하면 안 된다", "mustnot.hamyeon", "mustnot.haeseoneun") == "검증해서는 안 된다"
    assert suggest("써도 무방하다", "may.mubang", "may.haedo") == "써도 된다"
    assert suggest("봐야만 한다", "must.haeyaman", "must.haeya") == "봐야 한다"
    assert suggest("볼 필요가 있다", "must.pilyo", "must.haeya") is None


def test_noun_iha_is_copula_not_hayeoya():
    src = "## 요구사항\n\n- 응답 시간은 p99 300ms 이하여야 한다.\n- 서버는 값을 확인해야 한다.\n"
    assert pairs(src, "R3") == []


def test_heoyong_and_seontaek_are_not_modality_forms():
    src = "서버는 읽기만 허용한다. 이 필드는 선택 사항이다. 클라이언트는 다시 시도해도 된다.\n"
    assert pairs(src, "R3") == []
