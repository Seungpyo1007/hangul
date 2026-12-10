"""git 훅(hangul_hook.py) 테스트. 실행: uv run --with pytest python -m pytest .githooks"""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("hangul_hook", Path(__file__).with_name("hangul_hook.py"))
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)


def test_stamp_is_appended_once():
    once = H.with_stamp("# 제목\n\n본문이다.\n")
    assert once == f"# 제목\n\n본문이다.\n\n{H.STAMP}\n"
    assert H.with_stamp(once) == once


def test_stamp_replaces_old_version_and_trailing_blank_lines():
    old = "본문이다.\n\n\n<!-- hangul-lint 0.0.1 검사 통과 -->\n\n"
    assert H.with_stamp(old) == f"본문이다.\n\n{H.STAMP}\n"


def test_stamp_moves_to_end_when_text_was_added_below_it():
    want = f"본문이다.\n\n덧붙인 줄이다.\n\n{H.STAMP}\n"
    assert H.with_stamp(f"본문이다.\n\n{H.STAMP}\n덧붙인 줄이다.\n") == want
    assert H.with_stamp(f"본문이다.\n{H.STAMP}\n\n덧붙인 줄이다.\n") == want  # 두 문단이 붙지 않는다


def test_stamp_inside_code_block_is_kept():
    text = f"예시다.\n\n```md\n{H.STAMP}\n```\n"
    assert H.with_stamp(text) == f"예시다.\n\n```md\n{H.STAMP}\n```\n\n{H.STAMP}\n"


def test_header_format():
    for ok in ("feat(linter): 괄호 앞 띄어쓰기 규칙 추가", "docs: README 설치 절 보강", "feat!: 설정 키 이름 변경"):
        assert H.check_header(ok) == [], ok
    assert H.check_header("괄호 앞 띄어쓰기 규칙 추가")  # 유형 없음
    assert H.check_header("feature: 규칙 추가")  # 모르는 유형
    assert H.check_header("fix(Linter): 규칙 수정")  # 범위는 소문자
    assert H.check_header("fix: 규칙 수정.")  # 마침표
    assert H.check_header("fix: " + "가" * 70)  # 72자 초과


def test_strip_message_drops_comments_and_verbose_diff():
    raw = ("fix: 규칙 수정\n\n본문이다.\n# 주석\n"
           "# ------------------------ >8 ------------------------\ndiff --git a/x b/x\n")
    assert H.strip_message(raw) == "fix: 규칙 수정\n\n본문이다."


def test_commit_msg_blocks_errors_and_passes_clean_message(tmp_path):
    def run(text):
        p = tmp_path / "MSG"
        p.write_text(text, encoding="utf-8")
        return H.commit_msg(str(p))

    assert run("feat: 메시지 검사 추가\n\n콘텐츠를 검사한다.\n") == 0
    assert run("feat: 메세지 검사 추가\n\n검사한다.\n") == 1  # 제목의 표기 오류
    assert run("feat: 메시지 검사 추가\n\n컨텐츠를 검사한다.\n") == 1  # 본문의 표기 오류
    assert run("메시지 검사 추가\n") == 1  # 형식
    assert run("feat: 메시지 검사 추가\n본문이 바로 붙었다.\n") == 1  # 빈 줄 없음
    assert run("Merge branch 'main'\n") == 0
    assert run("# 주석만 있다\n") == 0  # 빈 메시지는 git이 막는다


def test_repo_config_sets_style_by_path():
    cfg = H.load_config(H.find_config(H.ROOT / "README.md"))
    assert cfg.for_file(H.ROOT / "README.md").style_default == "hapnida"
    assert cfg.for_file(H.ROOT / "skills" / "spec-writing" / "SKILL.md").style_default == "handa"
