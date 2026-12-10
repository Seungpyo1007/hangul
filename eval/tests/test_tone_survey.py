"""글 종류별 말투 조사(eval/tone_survey.py). 네트워크 없이 돈다."""

import pytest

import tone_survey as T


def test_lines_rule_and_extra_classes():
    c = T.classify_text("설치했어\n그거 버그야 ㅋㅋ\n좋네요ㅎㅎ\n확인하세요\n내일 주문해야 함\n", lines=True)
    assert c == {"BANMAL": 1, "NOUNSTOP": 1, "HAEYO": 1, "SEYO": 1, "NOMINAL": 1}
    assert T.classify_text("서버가 처리한다. 로그를 남깁니다.\n") == {"HANDA": 1, "HAPSYO": 1}


def test_extract_selector_blocks():
    html = ('<div class="x"><p>첫 문장이다.</p><div>안쪽 글이다.</div><ul><li>항목 하나</li></ul>'
            '<script>var a = "스크립트";</script><table><tr><td>표 칸</td></tr></table></div>'
            '<div class="y">밖의 글</div><span class="x">둘째 묶음</span>')
    assert T.extract(html, "div.x") == ["첫 문장이다.\n안쪽 글이다.\n- 항목 하나"]
    assert T.extract(html, "*.x") == ["첫 문장이다.\n안쪽 글이다.\n- 항목 하나", "둘째 묶음"]
    assert T.extract("<p>전체</p><p>글</p>") == ["전체\n글"]


def test_feed_items_rss_and_atom():
    rss = ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item><link>https://a/1</link>'
           '<content:encoded><![CDATA[<p>본문이다.</p>]]></content:encoded></item></channel></rss>')
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="https://b/1"/>'
            '<content type="html">&lt;p&gt;요약이다&lt;/p&gt;</content></entry></feed>')
    assert T.feed_items(rss) == [{"link": "https://a/1", "content": "<p>본문이다.</p>"}]
    assert T.feed_items(atom) == [{"link": "https://b/1", "content": "<p>요약이다</p>"}]


def test_document_and_type_decision():
    rules = {"min_sentences": 3, "sentence_share": 0.6, "gaejosik_share": 0.6}
    assert T.doc_style({"HAPSYO": 5, "HANDA": 1, "FRAGMENT": 2}, rules) == (False, "hapnida", True)
    assert T.doc_style({"NOMINAL": 7, "HANDA": 3}, rules) == (True, "handa", True)
    assert T.doc_style({"HAPSYO": 2, "FRAGMENT": 1}, rules) == (False, None, False)
    src = {"rules": {"document": rules, "type_share": 0.7}, "types": {"a": "가", "b": "나", "c": "다"},
           "sources": [{"id": "s1", "type": "a", "comment_type": "c"}, {"id": "s2", "type": "b"}]}
    hap = {"HAPSYO": 4}
    results = {"sources": {
        "s1": {"items": [{"counts": hap}] * 3 + [{"counts": {"HANDA": 4}}],
               "comments": [{"counts": {"HAEYO": 3}}, {"counts": {"BANMAL": 3}}]},
        "s2": {"items": [{"counts": {"NOMINAL": 5}}] * 3, "comments": []}}}
    summary, decision = T.summarize(results, src)
    assert decision["a"] == {"style": "hapnida", "share": 0.75}
    assert decision["b"] == {"style": "gaejosik", "share": 1.0}
    assert decision["c"] == {"style": "unclear", "share": 0.5}
    assert summary["a"]["style_docs"]["hapnida"] == 3


def test_committed_results_verify():
    if not T.RESULTS.exists():
        pytest.skip("조사 결과가 아직 없다")
    assert T.verify(check_cache=False) == []
