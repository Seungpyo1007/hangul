from conftest import lint, pairs


def olds(text, rule, **cfg):
    return [o for r, o, n in pairs(text, rule, **cfg)]


def test_haeyo_majority_and_enforced_hint():
    src = "값은 바뀔 수 있어요. 설정을 다시 읽어요. 캐시는 비운다.\n"
    assert olds(src, "R4.style") == ["캐시는 비운다"]
    got = [f for f in lint("설정을 바꾼다. 캐시를 비웁니다.\n", rules=["R4"], style_default="haeyo", style_enforce=True)
           if f.rule == "R4.style"]
    assert len(got) == 2
    assert "설정한 기본 문체는 해요체" in got[0].message and "'한다'→'해요'" in got[0].message
    assert "'합니다'→'해요'" in got[1].message


def test_seyo_is_neutral_except_in_handa():
    assert olds("설치합니다. 설정을 확인하세요. 실행합니다.\n", "R4.style") == []
    assert olds("설치해요. 설정을 확인하세요. 실행해요.\n", "R4.style") == []
    assert olds("설치해요. 설정을 확인하세요.\n", "R4.style", style_default="haeyo", style_enforce=True) == []
    assert olds("설치한다. 설정을 확인하세요.\n", "R4.style") == ["설정을 확인하세요"]


def test_seyo_does_not_tip_the_majority():
    got = olds("설치한다. 설정한다. 확인하세요. 저장하세요. 실행하세요.\n", "R4.style")
    assert got == ["확인하세요", "저장하세요", "실행하세요"]

