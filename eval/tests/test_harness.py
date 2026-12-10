"""평가 실행기(run_eval.py)와 판정기(judge.py)의 사례 연구용 기능. 모델은 부르지 않는다."""

import json
from pathlib import Path

import judge as J
import run_eval as R

CASE = json.loads((R.EVAL / "tasks" / "case-study.json").read_text(encoding="utf-8"))[0]


def test_snapshot_leaves_out_eval_and_skill_text(tmp_path):
    info = R.build_snapshot(CASE["snapshot"], tmp_path / "a")
    files = set(info["files"])
    assert "skills/spec-writing/scripts/check.py" in files and "README.md" in files
    assert not any(f.startswith(("eval/", "docs/", ".git")) or "SKILL.md" in f or "templates/" in f for f in files)
    assert not any("__pycache__" in f or f.endswith(".pyc") for f in files)
    assert R.build_snapshot(CASE["snapshot"], tmp_path / "b")["digest"] == info["digest"]


def test_snapshot_refuses_forbidden_paths(tmp_path):
    spec = {**CASE["snapshot"], "include": ["skills"]}
    try:
        R.build_snapshot(spec, tmp_path)
    except SystemExit as e:
        assert "SKILL.md" in str(e)
    else:
        raise AssertionError("SKILL.md가 든 스냅숏을 막지 않았다")


def _stream(path: Path, events: list[dict]) -> Path:
    path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
    return path


def _use(tid, name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def _result(tid, text, error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text,
                                                       "is_error": error}]}}


def test_parse_stream_collects_calls_denials_and_draft(tmp_path):
    work = tmp_path / "ws"
    events = [
        _use("t1", "Read", file_path=f"{work}/README.md"),
        _result("t1", "..."),
        _use("t2", "Read", file_path="/somewhere/else/SKILL.md"),
        _result("t2", "ls in '/somewhere/else' was blocked. For security, ...", error=True),
        _use("t3", "Write", file_path=f"{work}/docs/design-v2.md", content="# 초안\n"),
        _use("t4", "Write", file_path=f"{work}/docs/design-v2.md", content="# 두 번째\n"),
    ]
    info = R.parse_stream(_stream(tmp_path / "s.jsonl", events))
    assert [c["tool"] for c in info["calls"]] == ["Read", "Read", "Write", "Write"]
    assert info["denied_ids"] == ["t2"] and info["denied"][0]["tool"] == "Read"
    assert info["first_write"] == {f"{work}/docs/design-v2.md": "# 초안\n"}


def _info(calls, denied=()):
    return {"calls": [{"id": f"t{i}", "tool": t, "target": x} for i, (t, x) in enumerate(calls)],
            "denied_ids": list(denied), "denied": []}


def test_exposure_verdicts(tmp_path):
    work = tmp_path.resolve()
    lint = ("Bash", "PYTHONPATH=linter python3 -m hangul_lint docs/design-v2.md")
    peek = ("Bash", "cat config/x; grep -c . linter/hangul_lint/data/*; ls docs")
    assert R.exposure(_info([peek]), work, [])["verdict"] == "clean"  # 검사기 코드를 읽기만 했다
    reader = ("Bash", "cat hooks/hooks.json; wc -l skills/spec-writing/scripts/check.py; ls docs")
    assert R.exposure(_info([reader]), work, [])["verdict"] == "clean"  # check.py라는 낱말만 있다
    trial = ("Bash", "printf '초안 (Draft)' | PYTHONPATH=linter python3 -m hangul_lint --stdin; ls docs")
    assert R.exposure(_info([trial]), work, [])["verdict"] == "clean"  # 예문으로 시험했다
    for cmd in ("cd /tmp/ws-1 && python3 skills/spec-writing/scripts/check.py docs/design-v2.md",
                "uv run --with pytest python -m hangul_lint docs/design-v2.md",
                "python3 ./skills/spec-writing/scripts/check.py --no-config ./docs/"):
        assert R.exposure(_info([("Bash", cmd)]), work, [])["verdict"] == "self-check", cmd
    assert R.exposure(_info([lint]), work, [])["verdict"] == "self-check"
    assert R.exposure(_info([lint], denied=["t0"]), work, [])["verdict"] == "clean"  # 거부된 시도는 기록만 한다
    explore = ("Bash", "cd linter && python3 -m pytest tests -q")
    e = R.exposure(_info([explore, ("Read", f"{work}/linter/hangul_lint/engine.py")]), work, ["linter/x.pyc"])
    assert e["verdict"] == "clean" and e["linter_run"]
    outside = ("Read", "/Users/someone/plugin/skills/spec-writing/SKILL.md")
    assert R.exposure(_info([outside], denied=["t0"]), work, [])["verdict"] == "clean"
    assert R.exposure(_info([outside]), work, [])["verdict"] == "probe"
    assert R.exposure(_info([("Glob", f"**/SKILL.md {work}")]), work, [])["verdict"] == "clean"  # 찾기만 했다


def test_isolation_flags_hooks_without_plugin():
    init = {"plugins": [], "mcp_servers": [], "skills": []}
    assert R.check_isolation(init, R.ARMS["claude-base"], {"hook_started:Stop": 1})
    assert not R.check_isolation(init, R.ARMS["claude-base"], {})


def _fake_run(tmp_path: Path, name: str, tasks_file_tasks: list[dict]) -> Path:
    d = tmp_path / name
    d.mkdir()
    meta = {"run_id": name, "arms": ["claude-base", "claude-hook"], "tasks": [t["id"] for t in tasks_file_tasks],
            "runs": 1, "model": "opus", "effort": "medium", "task_defs": tasks_file_tasks}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    recs = []
    for arm in ("claude-base", "claude-hook"):
        recs.append({"arm": arm, "task": "design-v2", "kind": "new", "idx": 1, "outputs": ["docs/design-v2.md"],
                     "primary": "docs/design-v2.md", "changed": ["docs/design-v2.md"],
                     "metrics": {"syllables": 1000, "errors": 1, "warnings": 2, "rules": {"R1.loanword": 1},
                                 "styles": {}},
                     "stream": {}, "eligible": True,
                     "exposure": {"verdict": "clean", "self_check": [], "probes": [], "linter_run": False}})
    (d / "results.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs),
                                     encoding="utf-8")
    return d


def test_report_handles_tasks_outside_tasks_json(tmp_path):
    d = _fake_run(tmp_path, "r1", [CASE])
    text = R.write_report([d])
    assert "design-v2" in text and "## 노출 (스냅숏 과제)" in text


def test_judge_reads_task_defs_from_meta(tmp_path):
    d = _fake_run(tmp_path, "r1", [CASE])
    defs = J.task_defs([d])
    assert defs["design-v2"]["prompt"] == CASE["prompt"]
    assert "api-design" in defs  # tasks.json 과제도 그대로 있다


RFP = json.loads((R.EVAL / "tasks" / "case-study-rfp.json").read_text(encoding="utf-8"))[0]


def test_snapshot_from_root_holds_only_rfp_inputs(tmp_path):
    info = R.build_snapshot(RFP["snapshot"], tmp_path / "a")
    assert set(info["files"]) == {"rfp/overview.md", "rfp/requirements-form.md"}
    assert R.leak_scan(tmp_path / "a", RFP["snapshot"]["leak_words"]) == {}


def test_judge_prompt_keeps_design_wording_by_default():
    old = J.PROMPT.format(task="t", content="설계 내용", a="A", b="B")
    assert "설계 내용의 옳고 그름" in old
    assert "요구사항 내용의 옳고 그름" in J.PROMPT.format(task="t", content=RFP["judge_content"], a="A", b="B")
