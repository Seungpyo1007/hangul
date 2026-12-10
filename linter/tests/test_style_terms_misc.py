from pathlib import Path

from conftest import fixed, lint, pairs
from hangul_lint.config import Config
from hangul_lint.engine import lint_text


def test_style_majority_and_enforce():
    src = "서버가 처리한다. 결과를 저장한다. 로그를 남깁니다.\n"
    got = [o for r, o, n in pairs(src, "R4.style")]
    assert got == ["로그를 남깁니다"]
    src2 = "처리합니다. 저장합니다. 기록한다.\n"
    assert [o for r, o, n in pairs(src2, "R4.style")] == ["기록한다"]
    assert len(pairs(src2, "R4.style", style_enforce=True)) == 2


def test_quoted_ui_text_is_not_style():
    assert pairs('버튼은 "저장했어요"를 보여 준다. 저장한다.\n', "R4") == []


def test_nominal_in_prose():
    got = pairs("서버가 처리한다. 배포 완료.\n", "R4.nominal")
    assert got and got[0][1] == "배포 완료"


def test_list_mixing_needs_three_items():
    two = "- 요청을 받는다.\n- 응답 전송\n"
    three = "- 요청을 받는다.\n- 응답을 보낸다.\n- 로그 기록\n"
    assert pairs(two, "R4.list") == []
    assert [o for r, o, n in pairs(three, "R4.list")] == ["로그 기록"]


def test_term_mixing_and_exclusions():
    src = "사용자는 로그인한다. 사용자가 나간다. 유저가 들어온다. 풀 리퀘스트와 요청은 다르다.\n"
    got = pairs(src, "R5")
    assert got == [("R5.mixed", "유저", None)]


def test_project_glossary(tmp_path: Path):
    (tmp_path / ".hangul").mkdir()
    (tmp_path / ".hangul" / "glossary.tsv").write_text("preferred\tvariants\tlevel\n테넌트\t테넌시|입주민\terror\n")
    (tmp_path / ".hangul.toml").write_text("")
    from hangul_lint.config import load_config

    cfg = load_config(tmp_path / ".hangul.toml")
    res = lint_text("입주민을 만든다.\n", "x.md", cfg)
    f = [f for f in res.findings if f.rule == "R5.glossary"][0]
    assert (f.old, f.new, f.level) == ("입주민을", "테넌트를", "error")


def test_double_passive():
    cases = {
        "저장되어진다.": "저장된다.",
        "보여지는 값": "보이는 값",
        "쓰여진 글": "쓰인 글",
        "잊혀졌다.": "잊혔다.",
        "나뉘어져 있다.": "나뉘어 있다.",
        "생성되어질 것이다.": "생성될 것이다.",
        "닫혀집니다.": "닫힙니다.",
    }
    for src, want in cases.items():
        assert fixed(src) == want, src


def test_translationese_no_false_positive():
    for src in ["정하여진 규칙", "주어진 값", "이루어진 합의", "알려진 문제", "밝혀진 원인", "권한을 가지게 된다."]:
        assert [r for r, o, n in pairs(src, "R6") if r != "R6.have"] == [], src


def test_translationese_warnings():
    got = dict((r, n) for r, o, n in pairs("사용자는 값을 변경하는 것이 가능하다.", "R6"))
    assert got["R6.ability"] == "변경할 수 있다"
    got = dict((r, n) for r, o, n in pairs("권한을 가진 사용자", "R6"))
    assert got["R6.have"] == "권한이 있는"
    got = [(o, n) for r, o, n in pairs("모든 사용자들이 본다.", "R6")]
    assert got == [("들이", "가")]
    got = [(o, n) for r, o, n in pairs("만들어지게 된다.", "R6")]
    assert got == [("만들어지게 된다", "만들어진다")]


def test_vague_only_in_requirements_and_capped():
    assert pairs("서버는 적절히 처리한다.\n", "R7") == []
    assert pairs("서버는 적절히 처리해야 한다.\n", "R7")
    assert pairs("서버는 200ms 안에 빠르게 응답해야 한다.\n", "R7") == []
    many = "적절히 해야 한다. 충분히 해야 한다. 원활하게 해야 한다. 유연하게 해야 한다.\n"
    assert len(pairs(many, "R7")) == 3


def test_light_mode_reports_only_r1_r2_errors():
    src = "메세지를 보낸다. 로그를 남깁니다. 처리한다. 저장한다.\n"
    res = lint_text(src, "x.md", Config(), mode="light")
    assert {f.rule for f in res.findings} == {"R1.loanword"}


def test_disable_comment():
    src = "<!-- hangul-disable-next-line R1 -->\n메세지\n메세지\n"
    assert len(pairs(src, "R1")) == 1


def test_fix_is_idempotent_and_skips_non_nfc():
    import unicodedata

    src = "메세지를 보낸다. JSON를 받는다. 최대값은 3이다. 저장되어진다. 로그를 볼수 있다.\n"
    once = fixed(src)
    assert fixed(once) == once
    assert "메시지를" in once and "JSON을" in once and "볼 수 있다" in once
    nfd = unicodedata.normalize("NFD", src)
    assert fixed(nfd) == nfd


def test_no_autofix_for_correction_examples_and_paren_glosses(tmp_path):
    assert fixed("표기 예: 메세지→메시지, JSON를→JSON을\n") == "표기 예: 메세지→메시지, JSON를→JSON을\n"
    (tmp_path / ".hangul").mkdir()
    (tmp_path / ".hangul" / "glossary.tsv").write_text("preferred\tvariants\tlevel\n테넌트\t고객사\terror\n")
    (tmp_path / ".hangul.toml").write_text("")
    from hangul_lint.config import load_config
    from hangul_lint.engine import fix_text

    cfg = load_config(tmp_path / ".hangul.toml")
    for src in ["고객사(테넌트)가 올린다.\n", "테넌트(고객사)가 올린다.\n"]:
        assert fix_text(src, "x.md", cfg)[0] == src
    assert fix_text("고객사가 올린다.\n", "x.md", cfg)[0] == "테넌트가 올린다.\n"


def test_list_item_with_trailing_note_counts_as_sentence():
    src = ("- **A안**: 빠르지만 중복이 생긴다.\n- **B안**: 정확하지만 느리다.\n"
           "- **C안**: 범위 예약으로 비용을 줄인다. → **채택**.\n")
    assert pairs(src, "R4.list") == []
