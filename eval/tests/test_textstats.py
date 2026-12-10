"""사례 연구 지표(eval/textstats.py)."""

import textstats as T


def test_code_and_quotes_are_not_english_mixing():
    st = T.analyze("`hook`을 쓴다. hook을 쓴다. '초안 (Draft)'처럼 쓰지 않는다.\n")
    assert st["english"]["lower"] == 1
    assert st["english"]["capital"] == 0
    assert st["paren"]["spaced"] == 0


def test_english_categories():
    st = T.analyze("Codex CLI가 hook 설정을 읽는다. v2에서 바꾼다.\n")
    e = st["english"]
    assert (e["acronym"], e["capital"], e["lower"]) == (1, 1, 1)  # v2는 판 번호라서 세지 않는다


def test_paren_spacing():
    st = T.analyze("초안 (Draft)을 쓴다. 초안(Draft)을 쓴다. `check.py` (스킬용)를 돌린다.\n")
    assert st["paren"] == {"spaced": 2, "attached": 1}


def test_tables_are_not_prose():
    st = T.analyze("| 필드 | 형식 |\n|---|---|\n| id | string (불변) |\n")
    assert st["english"]["lower"] == 0 and st["paren"]["spaced"] == 0


def test_gloss_repeat_needs_same_pair():
    st = T.analyze("웹훅(webhook)을 쓴다. 웹훅(webhook)을 다시 쓴다.\n")
    assert st["gloss"]["repeated"] == 1
    st = T.analyze("Base URL (운영)을 쓴다. Base URL (스테이징)도 쓴다.\n")
    assert st["gloss"]["repeated"] == 0


def test_requirement_forms_and_mixed_levels():
    st = T.analyze("## 요구사항\n\n서버는 서명을 검증해야 한다. 서버는 로그를 남기어야 한다. 서버는 응답을 보내야 한다. "
                   "관리자는 설정을 바꾸도록 한다.\n")
    m = st["modality"]
    assert m["forms"]["must.haeya"] == 3
    assert m["amb"] == 1
    st = T.analyze("서버는 서명을 검증해야 한다. 서버는 로그를 남겨야만 한다.\n")
    assert st["modality"]["mixed_levels"] == ["must"]


def test_noun_endings_and_mixed_lists():
    st = T.analyze("서버가 검사한다. 결과를 저장함.\n\n- 검사한다.\n- 결과 저장\n")
    assert st["endings"]["para_noun_ratio"] == 0.5
    assert st["endings"]["list_groups"] == 1 and st["endings"]["list_mixed"] == 1


def test_translationese_markers():
    st = T.analyze("검사가 수행된다. 이 작업은 사용자에 의해 이루어진다. 훅을 통해 알린다.\n")
    assert st["translationese"]["by"] == {"수행": 1, "에 의해": 1, "이루어지": 1, "을/를 통해": 1}


def test_term_minority():
    st = T.analyze("검사기를 돌린다. 린터가 오류를 낸다. 검사기는 빠르다.\n")
    assert st["terms"]["검사기"] == {"검사기": 2, "린터": 1}
    assert st["term_minority"] == 1 and st["term_mixed"] == ["검사기"]
    st = T.analyze("`hangul-lint`와 hangul-lint를 쓴다.\n")
    assert "검사기" not in st["terms"]  # 제품 이름 속 lint는 용어로 세지 않는다


def test_example_like_lint_findings():
    assert T.analyze("서버는 메세지를 보낸다.\n")["lint"]["example_like"] == 0
    assert T.analyze("'메세지'는 틀린 표기다.\n")["lint"]["example_like"] == 1
    assert T.analyze("메세지→메시지로 고친다.\n")["lint"]["example_like"] == 1


def test_marks_point_into_source():
    text = "서버는 메세지를 보낸다. hook을 통해 알린다.\n"
    st = T.analyze(text, marks=True)
    kinds = {(m["kind"], text[m["start"] : m["end"]]) for m in st["marks"]}
    assert ("en", "hook") in kinds
    assert ("tr", "을 통해") in kinds
    assert any(k == "lint" and "메세지" in s for k, s in kinds)


def test_medoid_picks_the_middle_run():
    vecs = {"1": [0.0, 0.0], "2": [1.0, 1.0], "3": [9.0, 9.0]}
    assert T.medoid(vecs, list(vecs.values())) == "2"
    assert T.medoid({"1": [1.0, 1.0], "2": [1.0, 1.0]}, [[1.0, 1.0]]) == "1"  # 동점은 번호가 작은 쪽
