import pytest

from hangul_lint.document import Document
from hangul_lint.segment import classify


@pytest.mark.parametrize(
    "text,cls",
    [
        ("서버는 요청을 처리한다.", "HANDA"),
        ("유효한 주소는 아니다.", "HANDA"),
        ("요청을 처리합니다.", "HAPSYO"),
        ("버전을 확인하세요.", "HAPSYO"),
        ("함께 시작합시다.", "HAPSYO"),
        ("요청을 처리해요.", "HAEYO"),
        ("이것이 필요.", "NOUNSTOP"),
        ("배포 완료.", "NOUNSTOP"),
        ("검증함.", "NOMINAL"),
        ("다음과 같다:", "LABEL"),
        ("왜 실패하는가?", "QUESTION"),
        ("살펴보자.", "HANDA"),
        ("참고하라.", "HANDA"),
        ("사용자.", "NOUNSTOP"),
        ("지정한다(필수).", "HANDA"),
        ("(또는 배타적으로).", "OTHER"),
        ("사용자 관리", "FRAGMENT"),
        ("주요 기능의 개요", "FRAGMENT"),
        ("다음", "FRAGMENT"),
    ],
)
def test_classify(text, cls):
    assert classify(text) == cls


def test_sentence_split_keeps_decimals_abbrev_and_parens():
    doc = Document.from_text("버전 1.2를 쓴다. 예(e.g. 이것. 저것)를 든다. 끝이다.\n")
    texts = [doc.sentence_text(i, masked=False) for i in range(len(doc.sentences))]
    assert texts == ["버전 1.2를 쓴다.", "예(e.g. 이것. 저것)를 든다.", "끝이다."]


def test_line_end_without_period_splits():
    doc = Document.from_text("첫 문장이다\n두 번째 문장이다.\n")
    assert len(doc.sentences) == 2


def test_list_groups_and_sections():
    doc = Document.from_text("# 요구사항\n## 인증\n- 하나\n- 둘\n  - 하위\n- 셋\n\n문단.\n\n- 새 목록\n")
    lists = [u for u in doc.units if u.kind == "list"]
    assert [u.group for u in lists] == [0, 0, 1, 0, 2]
    assert lists[0].sections == ("요구사항", "인증")
