import pytest

from conftest import lint, pairs


@pytest.mark.parametrize(
    "src,new",
    [
        ("JSON를 받는다.", "을"),
        ("API은 공개한다.", "는"),
        ("API이 응답한다.", "가"),
        ("SQL으로 조회한다.", "로"),
        ("`config.yaml`으로 설정한다.", "로"),
        ("`user_id`을 넘긴다.", "를"),
        ("`getUserId()`을 부른다.", "를"),
        ("PostgreSQL를 쓴다.", "을"),
        ("토큰(token)를 검증한다.", "을"),
        ("[설정 문서](/docs/a)을 본다.", "를"),
        ("[설정](/docs/a)를 본다.", "을"),
        ("JSON와 XML", "과"),
        ("JSON라는 형식", "이라"),
        ("JSON였다.", "이었"),
    ],
)
def test_wrong_particle(src, new):
    got = pairs(src, "R2")
    assert got and got[0][2] == new, got


@pytest.mark.parametrize(
    "src",
    [
        "JSON을 받는다.",
        "API는 공개한다.",
        "API이다.",
        "SQL로 조회한다.",
        "JSON파일을 연다.",
        "API가이드",
        "v2를 쓴다.",
        "S3를 쓴다.",
        "`npm install`을 실행한다.",
        "`<path>`를 넘긴다.",
        "컨트롤러(들)은 동작한다.",
        "NIC을 붙인다.",
        "RBAC으로 제어한다.",
        "XYZ를 쓴다.",
        "`maxRetries`를 정한다.",
    ],
)
def test_no_false_positive(src):
    assert pairs(src, "R2") == []


def test_unknown_acronym_is_warning_without_autofix():
    f = lint("ABC을 쓴다.", rules=["R2"])[0]
    assert (f.level, f.new, f.fixable) == ("warning", "를", False)


def test_word_like_caps_are_not_spelled_out():
    for src in ["읽기는 `ONE`으로 낮춘다.\n", "ACK를 보낸다.\n", "ACK을 보낸다.\n", "SYN을 보낸다.\n"]:
        assert pairs(src, "R2") == [], src
