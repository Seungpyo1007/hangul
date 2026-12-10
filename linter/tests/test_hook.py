import json

import pytest

from hangul_lint import hook


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("HANGUL_HOOK_LOG", raising=False)
    proj = tmp_path / "proj"
    (proj / "docs").mkdir(parents=True)
    (proj / ".hangul.toml").write_text("", encoding="utf-8")
    return proj


def post(proj, path, tool="Write", resp=None, ti=None, sid="s"):
    inp = {"session_id": sid, "cwd": str(proj), "tool_name": tool,
           "tool_input": {"file_path": str(path), **(ti or {})}, "tool_response": resp or {"type": "create"}}
    return hook.post_tool_use(inp)


def stop(proj, active=False, sid="s"):
    return hook.stop({"session_id": sid, "cwd": str(proj), "stop_hook_active": active})


def test_changed_lines_from_patch():
    patch = [{"oldStart": 3, "newStart": 3, "lines": [" a", "-b", "+c", "+d", " e"]}]
    assert hook.changed_lines("Edit", {}, {"structuredPatch": patch}, "") == {4, 5}
    assert hook.changed_lines("Write", {}, {"type": "create"}, "") is None
    text = "가\n나\n다라\n"
    assert hook.changed_lines("Edit", {"new_string": "다라"}, {}, text) == {3}


def test_write_new_doc_fixes_unique_errors_and_queues_warnings(env):
    doc = env / "docs" / "a.md"
    doc.write_text("서버는 메세지를 보낸다. JSON를 받는다. 로그를 남깁니다.\n", encoding="utf-8")
    out = post(env, doc)
    assert doc.read_text(encoding="utf-8") == "서버는 메시지를 보낸다. JSON을 받는다. 로그를 남깁니다.\n"
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "'JSON를' → 'JSON을'" in ctx and "다시 읽는다" in ctx
    assert "decision" not in out
    first = stop(env)
    assert first["decision"] == "block" and "R4.style" in first["reason"]
    assert stop(env, active=True) is None
    assert stop(env) is None  # 이미 보여 준 경고는 다시 보이지 않는다


def test_edit_touches_only_changed_lines_and_follows_existing_style(env):
    doc = env / "docs" / "b.md"
    doc.write_text(
        "기존 메세지 설명입니다. 서비스는 알림을 보냅니다. 사용자는 설정을 바꿉니다.\n\n"
        "새로 쓴 줄이다. 타겟을 고른다.\n", encoding="utf-8")
    patch = [{"oldStart": 1, "newStart": 1, "lines": [" 기존", " ", "+새로 쓴 줄이다. 타겟을 고른다."]}]
    out = post(env, doc, tool="Edit", resp={"structuredPatch": patch})
    text = doc.read_text(encoding="utf-8")
    assert "기존 메세지" in text  # 바뀌지 않은 줄의 기존 위반은 건드리지 않는다
    assert "타깃을 고른다" in text
    assert "systemMessage" in out
    reason = stop(env)["reason"]
    assert "기존 문장의 문체는 합니다체" in reason


def test_without_config_only_notifies(env, tmp_path):
    free = tmp_path / "notes"
    free.mkdir()
    doc = free / "n.md"
    doc.write_text("메세지를 보낸다. 로그를 남깁니다.\n", encoding="utf-8")
    out = post(free, doc)
    assert doc.read_text(encoding="utf-8") == "메세지를 보낸다. 로그를 남깁니다.\n"
    assert "간이 검사" in out["hookSpecificOutput"]["additionalContext"]
    assert "decision" not in out


def test_ignores_non_markdown_and_non_korean(env):
    (env / "a.txt").write_text("메세지", encoding="utf-8")
    assert post(env, env / "a.txt") is None
    (env / "e.md").write_text("English only.\n", encoding="utf-8")
    assert post(env, env / "e.md") is None


def test_stop_scans_files_changed_outside_hooks(env):
    import os
    import time

    hook.session_start({"session_id": "s", "cwd": str(env)})
    doc = env / "docs" / "shell.md"
    doc.write_text("최대값을 정한다.\n", encoding="utf-8")
    t = time.time() + 2
    os.utime(doc, (t, t))
    out = stop(env)
    assert "최대값" in out["reason"]
    assert doc.read_text(encoding="utf-8") == "최대값을 정한다.\n"  # 훅을 거치지 않은 파일은 알리기만 한다


def test_main_never_fails(monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    assert hook.main(["post-tool-use"]) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Write"})))
    monkeypatch.setenv("HANGUL_LINT", "off")
    assert hook.main(["post-tool-use"]) == 0
    assert capsys.readouterr().out == ""


def test_edit_follows_existing_haeyo_doc(env):
    doc = env / "docs" / "h.md"
    doc.write_text("설정을 바꿀 수 있어요. 값은 바로 반영돼요. 로그는 남아요.\n\n새 줄을 추가한다.\n", encoding="utf-8")
    patch = [{"oldStart": 1, "newStart": 1, "lines": [" 설정", " ", "+새 줄을 추가한다."]}]
    post(env, doc, tool="Edit", resp={"structuredPatch": patch})
    assert "기존 문장의 문체는 해요체" in stop(env)["reason"]


def test_path_style_applies_to_new_doc_but_existing_style_wins(env):
    (env / ".hangul.toml").write_text('[style.paths]\n"docs/*" = "hapnida"\n', encoding="utf-8")
    new = env / "docs" / "guide.md"
    new.write_text("설치한다. 실행한다.\n", encoding="utf-8")
    post(env, new)
    assert "경로별로 정한 문체는 합니다체" in stop(env)["reason"]
    old = env / "docs" / "spec.md"
    old.write_text("서버는 요청을 받는다. 결과를 저장한다. 로그를 남긴다.\n\n새 문장을 쓴다.\n", encoding="utf-8")
    patch = [{"oldStart": 1, "newStart": 1, "lines": [" 서버는", " ", "+새 문장을 쓴다."]}]
    post(env, old, tool="Edit", resp={"structuredPatch": patch}, sid="t")
    assert stop(env, sid="t") is None  # 기존 문서가 한다체로 뚜렷하면 경로 설정보다 기존 문체를 따른다
