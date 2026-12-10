import pytest

from conftest import fixed, lint, pairs
from hangul_lint.rules.orthography import entries


@pytest.mark.parametrize(
    "src,old,new",
    [
        ("메세지를 보낸다.", "메세지", "메시지"),
        ("푸쉬메세지를 보낸다.", "푸쉬메세지", None),  # 두 항목이 각각 잡힌다(아래에서 따로 확인)
        ("컨셉을 정한다.", "컨셉을", "콘셉트를"),  # 받침이 바뀌면 조사도 바꾼다
        ("네트웍으로 보낸다.", "네트웍으로", "네트워크로"),
        ("최대값을 정한다.", "최대값", "최댓값"),
        ("재시도 회수를 센다.", "재시도 회수", "재시도 횟수"),
        ("갯수를 센다.", "갯수", "개수"),
        ("값이 갱신되야 한다.", "되야", "돼야"),
        ("배포해서는 안된다.", "서는 안된", "서는 안 된"),
        ("값을 저장하지않는다.", "지않", "지 않"),
        ("성공율은 99%이다.", "율", "률"),
        ("실패률은 1%이다.", "률", "율"),
        ("로그를 볼수 있다.", "볼수 ", "볼 수 "),
        ("처리할 수있다.", "처리할 수", "처리할 수 "),
        ("확인하는것이 좋다.", "는것", "는 것"),
        ("배포할때 확인한다.", "할때", "할 때"),
        ("조세 포탈 혐의와는 별개로, 이번 분기에는 포탈 사이트를 개편한다.", "포탈", "포털"),
    ],
)
def test_detects_and_fixes(src, old, new):
    got = [(o, n) for r, o, n in pairs(src, "R1")]
    if new is None:
        assert got
        return
    assert (old, new) in got or any(o.startswith(old.strip()) and n.startswith(new.strip()) for o, n in got), got


@pytest.mark.parametrize(
    "src",
    [
        "실수 없이 처리한다.",
        "필수가 없다.",
        "별수 없다.",
        "효율과 확률, 비율, 법률, 규율, 운율, 할인율을 본다.",
        "되도록 빨리 처리한다.",
        "설정되도록 한다.",
        "정하여진 값과 주어진 값, 이루어진 합의.",
        "가능할수록 좋다.",
        "물수건이 있다.",
        "조세 포탈 혐의.",
        "변화일 수 있다.",
        "만들려고 한다.",
        "Windows 노드에서 윈도우 컨테이너를 실행한다.",
        "어플라이 단계를 거친다.",
    ],
)
def test_no_false_positive(src):
    assert pairs(src, "R1") == []


def test_code_and_links_are_not_checked():
    src = "`메세지` 와 [링크](/메세지) 그리고\n```\n메세지\n```\n"
    assert pairs(src, "R1") == []


def test_contested_levels_and_allow():
    src = "컨텍스트를 넘긴다."
    assert lint(src, rules=["R1"])[0].level == "error"
    assert lint(src, rules=["R1"], contested="warn")[0].level == "warning"
    assert lint(src, rules=["R1"], contested="off") == []
    assert lint(src, rules=["R1"], allow=frozenset({"컨텍스트"})) == []


def test_fix_skips_quotes_and_table_rows_with_both_forms():
    src = '버튼 문구는 "메세지 보내기"이다.\n| 메세지 | 메시지 |\n|---|---|\n'
    assert fixed(src) == src


def test_every_entry_has_a_hit_and_its_canonical_is_clean():
    for e in entries():
        if e.exclude is None and e.doc_exclude is None:
            assert lint(f"가 {e.variant} 나", rules=["R1"]), e.variant
        assert e.variant not in e.canonical, e.variant
        canon_hits = [f for f in lint(f"{e.canonical}.", rules=["R1"]) if f.rule.startswith("R1")]
        assert canon_hits == [], (e.canonical, [(f.old, f.new) for f in canon_hits])
