from hangul_lint.markdown import CODE, MASK, mask_markdown


def test_length_and_lines_preserved():
    src = "---\ntitle: x\n---\n# 제목\n\n본문 `code` [링크](http://a.b/c) <b>굵게</b>\n```\n메세지\n```\n"
    md = mask_markdown(src)
    assert len(md.text) == len(src)
    assert md.text.count("\n") == src.count("\n")


def test_code_fence_front_matter_and_inline_code():
    src = "---\nk: 메세지\n---\n문장 `config.yaml`을 본다.\n```py\n메세지\n```\n"
    md = mask_markdown(src)
    assert "메세지" not in md.text
    i = src.index("`config.yaml`")
    assert md.text[i : i + 13] == CODE * 13
    assert md.code_spans[i + 13] == "config.yaml"


def test_unclosed_fence_masks_to_end():
    md = mask_markdown("문장.\n```\n메세지\n끝")
    assert "메세지" not in md.text and "끝" not in md.text


def test_link_target_masked_text_kept():
    src = "[설정 문서](/docs/설정)를 본다."
    md = mask_markdown(src)
    assert md.text.startswith("[설정 문서]")
    assert "/docs" not in md.text and MASK in md.text


def test_url_stops_at_hangul():
    md = mask_markdown("주소는 https://example.com/a입니다.")
    assert md.text.endswith("입니다.")


def test_disable_directives():
    src = (
        "<!-- hangul-disable R1 -->\n메세지\n<!-- hangul-enable -->\n"
        "메세지 <!-- hangul-disable-line -->\n"
        "<!-- hangul-disable-next-line R2 -->\nJSON를\n"
    )
    md = mask_markdown(src)
    assert len(md.disabled) == 3
    assert md.disabled[0].rules == frozenset({"R1"})
    assert md.disabled[1].rules is None
    assert md.disabled[2].rules == frozenset({"R2"})


def test_directive_inside_inline_code_is_ignored():
    md = mask_markdown("예시: `<!-- hangul-disable -->`\n메세지\n")
    assert md.disabled == []


def test_setext_heading_and_levels():
    md = mask_markdown("요구사항\n---\n\n## 하위\n")
    kinds = [(ln.kind, ln.level) for ln in md.lines]
    assert kinds[0] == ("heading", 2)
    assert kinds[3] == ("heading", 2)


def test_table_and_list_kinds():
    md = mask_markdown("| a | b |\n|---|---|\n| 1 | 2 |\n\n- 항목\n  이어짐\n")
    kinds = [ln.kind for ln in md.lines]
    assert kinds[:3] == ["table", "tabledelim", "table"]
    assert kinds[4:6] == ["list", "listcont"]


def test_directive_with_description_and_rule_ids():
    cases = {
        "<!-- hangul-disable: 예시 표기 -->": None,
        "<!-- hangul-disable R1 -- 예시 -->": frozenset({"R1"}),
        "<!-- hangul-disable r1, R6.have -->": frozenset({"R1", "R6.have"}),
    }
    for c, want in cases.items():
        assert mask_markdown(c + "\n메세지\n").disabled[0].rules == want, c
