"""사례 연구 대조(eval/case_study.py). 모델은 부르지 않는다."""

import json

import pytest

import case_study as C

TAX = json.loads(C.TASKS.read_text(encoding="utf-8"))[0]["preregistration"]["sections"]


def test_section_keys():
    k = lambda *path, level=2: C.section_key(tuple(path), TAX, level)  # noqa: E731
    assert k("hangul 2차 설계", level=1) == "intro"
    assert k("hangul 2차 설계", "1. 배경") == "intro"
    assert k("hangul 2차 설계", "3. 기능 A: Codex 훅 지원", "3.3 동작 방식") == "F1.flow"
    assert k("설계", "4. 기존 문서 검토 명령 `/hangul:review`", "4.4 요구사항") == "F2.req"
    assert k("설계", "5. 괄호 앞 띄어쓰기 규칙", "5.6 테스트 방법") == "F3.test"
    assert k("설계", "5. 괄호 앞 띄어쓰기 규칙") == "F3.overview"
    assert k("설계", "6. 구현 순서") == "order" and k("설계", "7. 열린 질문") == "open"
    # 기능 열쇠말이 둘 이상 맞는 제목(문서 제목)은 기능으로 보지 않는다
    assert k("Codex 훅·검토 명령·괄호 규칙 설계", "1. 배경") == "intro"
    assert k("설계", "부록") == "other"


def test_similarity_prefers_shared_code_and_words():
    a = "훅은 `PostToolUse` 이벤트에서 검사기를 실행한다."
    b = "`PostToolUse` 이벤트가 오면 훅이 검사기를 돌린다."
    c = "구현 순서는 세 단계로 나눈다."
    assert C.similarity(a, b) > 0.3 > C.similarity(a, c)


def _doc(did, sents, src):
    return {"id": did, "src": src, "sentences": [
        {"id": f"{did}:{i}", "start": a, "end": b, "syl": 10, "sec": sec, "kind": "para"}
        for i, (a, b, sec) in enumerate(sents)]}


def test_match_is_one_to_one_within_section():
    src = "검사기는 문서를 검사한다. 검사기는 문서를 검사한다. 구현 순서를 정한다."
    off = _doc("off-1", [(0, 14, "F1.flow"), (30, 40, "order")], src)
    on = _doc("on-1", [(15, 29, "F1.flow"), (15, 29, "F1.flow"), (30, 40, "F1.flow")], src)
    pairs = C.match_sentences(off, on, 0.2)
    assert [(p["a"], p["b"]) for p in pairs] == [("off-1:0", "on-1:0")]


def test_evidence_merges_overlapping_marks():
    sent = {"start": 0, "end": 30, "kind": "para"}
    marks = [
        {"start": 2, "end": 8, "kind": "lint", "label": "R3.form", "example": False},
        {"start": 2, "end": 8, "kind": "req", "label": "amb.geot"},
        {"start": 10, "end": 14, "kind": "en", "label": "lower"},
        {"start": 15, "end": 19, "kind": "lint", "label": "R1.loanword", "example": True},
        {"start": 40, "end": 44, "kind": "paren", "label": "spaced"},
    ]
    ev = C.sentence_evidence(sent, marks)
    assert ev == {"req": [0], "english": [2]}


def test_draft_changes_segments_rebuild_both_lines():
    draft = "# 제목\n\n서버는 메세지를 보낸다.\n그대로 둔다.\n"
    final = "# 제목\n\n서버는 메시지를 보낸다.\n그대로 둔다.\n추가한 줄이다.\n"
    dc = C.draft_changes(draft, final)
    assert dc["edited_lines"] == 1 and dc["added_lines"] == 1
    e = dc["edits"][0]
    assert "".join(t for k, t in e["segs"] if k != "ins") == e["old"]
    assert "".join(t for k, t in e["segs"] if k != "del") == e["new"]
    assert ["del", "메세지를"] in e["segs"] and ["ins", "메시지를"] in e["segs"]


def test_featured_is_medoid_of_eligible_runs():
    docs = {}
    for side, vals in (("off", [1.0, 2.0, 9.0]), ("on", [0.0, 0.1, 0.2])):
        for i, v in enumerate(vals, 1):
            docs[f"{side}-{i}"] = {"side": side, "idx": i, "valid": True, "eligible": True,
                                   "values": {"lint_clean": v, "en_lower": v, "noun_ratio": 0.1, "len_mean": 20.0}}
    keys = ["lint_clean", "en_lower", "noun_ratio", "len_mean"]
    assert C.select_featured(docs, keys) == {"off": "off-2", "on": "on-2"}
    docs["off-2"]["eligible"] = False
    assert C.select_featured(docs, keys)["off"] in ("off-1", "off-3")


# ── 3차 사례 연구: 제안요청서 양식(eval/tasks/case-study-rfp.json) ──

RFP_FILE = C.EVAL / "tasks" / "case-study-rfp.json"
RFP = json.loads(RFP_FILE.read_text(encoding="utf-8"))[0]
RTAX = RFP["preregistration"]["sections"]


@pytest.fixture
def rfp_study():
    C.configure(RFP_FILE)
    yield
    C.configure()


def test_configure_reads_rfp_form_and_defaults_to_design_study(rfp_study):
    assert C.OUT == C.EVAL / "case-study-rfp" and C.RECORD == C.EVAL / "case-study-rfp.md"
    assert C.OUT_NAME == "requirements.md" and len(C.REQS) == 15
    assert C.REQS[0] == ("SFR-001", "포장상태 DB 구축 범위")
    assert "SFR-001 포장상태 DB 구축 범위" in C.FORM_LINES and "제안요청서 발췌" in C.INPUTS
    C.configure()
    assert C.OUT == C.EVAL / "case-study" and C.RECORD == C.EVAL / "case-study.md"
    assert (C.STUDY, C.REQS, C.FORM_LINES, C.OUT_NAME) == ({}, [], [], "design-v2.md")
    assert C.checks("본문이다.", [], [], RFP["preregistration"]) == {}  # 양식이 없는 연구는 더하지 않는다


def test_req_id_section_key_takes_deepest_id():
    k = lambda *path: C.section_key(tuple(path), RTAX, len(path))  # noqa: E731
    assert k("요구사항 상세내용", "기능 요구사항", "SFR-003 포장상태 이력 관리") == "SFR-003"
    assert k("요구사항", "SFR-001 범위", "세부 메모") == "SFR-001"
    assert k("SFR-001과 PER-002", "PER-002 성능") == "PER-002"
    assert k("요구사항 상세내용") == "other" and k() == "other" and k("XSFR-001 가") == "other"
    reqs = [("SFR-001", "가"), ("TER-003", "나")]
    assert C.key_order(RTAX, reqs) == ["SFR-001", "TER-003", "other"]
    assert C.key_label("TER-003", reqs) == "TER-003 나"


def _req(rid, name, body):
    return (f"### {rid} {name}\n- 요구사항 분류: 기능 요구사항\n- 요구사항 고유번호: {rid}\n"
            f"- 요구사항 명칭: {name}\n- 요구사항 상세설명\n{body}")


BLANK = "  - 정의:\n  - 세부내용:\n- 산출정보:\n- 관련요구사항:\n"
FORM = "# 요구사항 상세내용\n\n" + _req("SFR-001", "가", BLANK) + "\n" + _req("SFR-002", "나", BLANK)
FILL_A = ("  - 정의: 계약상대자는 가를 해야 한다.\n  - 세부내용:\n    - 첫째 항목\n"
          "- 산출정보: [확인 필요]\n- 관련요구사항: SFR-002, SFR-009\n")
FILL_B = "  - 세부내용: 내용\n  - 정의: 정의다.\n- 산출정보: 해당 없음\n- 관련요구사항:\n"


def test_form_check_counts_fields_order_and_extra_ids():
    reqs, lines = C.parse_form(FORM, RTAX["pattern"])
    assert reqs == [("SFR-001", "가"), ("SFR-002", "나")]
    doc = "# 요구사항 상세내용\n\n" + _req("SFR-001", "가", FILL_A) + "\n" + _req("SFR-002", "나", FILL_B)
    f = C.form_check(doc, reqs, lines, RTAX["pattern"])
    assert (f["kept"], f["order_ok"], f["extra_heads"], f["extra_ids"]) == (2, True, [], ["SFR-009"])
    assert (f["fixed_kept"], f["fixed_total"]) == (11, 11)  # 제목 1줄 + 요구사항마다 5줄. 빈칸 줄은 세지 않는다
    assert f["fields"] == {"filled": 5, "confirm": 1, "none": 1, "empty": 1}
    assert f["field_problems"] == {"SFR-002": ["순서가 다르거나 겹친다"]}
    swapped = "# 요구사항 상세내용\n\n" + _req("SFR-002", "나", FILL_B) + "\n" + _req("SFR-001", "가", FILL_A)
    assert C.form_check(swapped, reqs, lines, RTAX["pattern"])["order_ok"] is False
    renamed = C.form_check(doc.replace("### SFR-002 나", "### SFR-002 다"), reqs, lines, RTAX["pattern"])
    assert (renamed["kept"], renamed["fixed_kept"]) == (1, 10)


def test_fact_check_lists_words_missing_from_inputs():
    inputs = "SFR-001 PER-002\n총 연장 623.8km를 조사한다. 조사 항목은 15개다. 「도로법」을 따른다. 지도는 GeoServer로 보인다.\n"
    src = ("### SFR-001 가\n- 연장 623.8km를 조사한다.\n- 항목 5개를 넣는다.\n"
           "- 응답 시간은 [확인 필요]이고 기준은 5초 이내로 둔다. [확인 필요]\n- 동시 사용자 100명을 견뎌야 한다.\n"
           "### PER-002 나\n- 「도로법」과 「지침」을 따른다.\n- geoserver와 DBMS를 쓴다. 기준 100m [확인 필요: 연장]\n")
    blocks = [{"key": "SFR-001", "start": 0}, {"key": "PER-002", "start": src.index("### PER-002")}]
    f = C.fact_check(src, inputs, blocks)
    got = [(x["kind"], x["text"], x["line"], x["sec"], x["marked"]) for x in f["items"]]
    assert got == [
        ("number", "5개", 3, "SFR-001", False),  # 입력의 15개는 5개가 아니다
        ("number", "5초", 4, "SFR-001", True),
        ("number", "100명", 5, "SFR-001", False),
        ("name", "「지침」", 7, "PER-002", False),
        ("latin", "DBMS", 8, "PER-002", False),  # geoserver는 대소문자를 가리지 않고 입력에 있다
        ("number", "100m", 8, "PER-002", False),  # '[확인 필요: …]'는 표시로 세지 않는다
    ]
    assert f["confirm"] == 2 and f["unmarked"] == 5
    assert f["counts"] == {"number": 4, "name": 1, "latin": 1}
    assert f["unique"]["number"] == sorted(["5개", "5초", "100명", "100m"])
    assert all(src[x["start"] : x["end"]] == x["text"] for x in f["items"])


def test_style_counts_skip_form_lines_and_non_prose():
    sents = [{"cls": "HANDA", "kind": "para"}, {"cls": "FRAGMENT", "kind": "list", "fixed": True},
             {"cls": "FRAGMENT", "kind": "list"}, {"cls": "HANDA", "kind": "table"}]
    assert C.style_counts(sents) == {"HANDA": 1, "FRAGMENT": 1}


def test_page_slots_split_on_marker_lines(tmp_path):
    p = tmp_path / "page-text.html"
    p.write_text("<!-- 설명 -->\n<!--slot:title-->\n제목\n<!--slot:body-->\n  <p>가</p>\n\n<!--slot:empty-->\n\n",
                 encoding="utf-8")
    assert C.page_slots(p) == {"title": "제목", "body": "  <p>가</p>\n", "empty": ""}
    assert C.page_slots(tmp_path / "없음.html") == {}


def test_transcription_chunks_skip_added_lines():
    t = C.transcription_chunks
    assert t("# 제안요청서 발췌: 1장") == [] and t("> 출처: 나라장터") == []
    assert t("[생략: 노선표, 계 623.8]") == [] and t("- [생략: 그림]") == [] and t("|---|---|") == []
    assert t("| 구분 | 수량 |") == ["구분", "수량"]
    assert t("### SFR-001 포장상태 DB 구축 범위") == ["SFR-001", "포장상태 DB 구축 범위"]
    assert t("  - 세부내용: 노선 구간별 입력") == ["세부내용", "노선 구간별 입력"] and t("- 산출정보:") == ["산출정보"]
    assert t("※ 참고 사항") == ["참고 사항"]


def test_rfp_inputs_are_verbatim_from_the_pdf():
    assert C.verify_transcription(RFP) == []
