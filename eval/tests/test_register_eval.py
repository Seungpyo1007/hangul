"""글 종류별 문체 평가: 과제 목록(eval/tasks/register.json), 문체 적합도, 이전 스킬 조건, 말투 판정."""

import json

import judge as J
import run_eval as R


def test_register_fit_counts_target_sentences():
    assert R.register_fit("설치합니다. 실행하세요. 설정한다.\n", "hapnida", set()) == (2, 3)
    assert R.register_fit("설치해요. 실행하세요. 설정합니다.\n", "haeyo", set()) == (2, 3)
    assert R.register_fit("설치한다. 실행하세요.\n", "handa", set()) == (1, 2)
    assert R.register_fit("- 시스템 구축\n- 데이터 이관함\n- 시험을 한다.\n", "gaejosik", set()) == (2, 3)
    assert R.register_fit("원래 있던 줄이다.\n새로 쓴 줄입니다.\n", "hapnida", {"원래 있던 줄이다."}) == (1, 1)


def test_register_tasks_are_complete():
    tasks = json.loads((R.EVAL / "tasks" / "register.json").read_text(encoding="utf-8"))
    assert {t["register"] for t in tasks} == set(R.REGISTER_KO)
    for t in tasks:
        assert 0 < t["register_min"] <= 1 and t["prompt"]
        assert not t.get("files") or (R.FILES / t["files"]).is_dir()
    form = next(t for t in tasks if t["id"] == "public-form")
    assert "### SFR-001 포장상태 DB 구축 범위" in R.input_lines(form)  # 양식 줄은 문체를 셀 때 뺀다


def test_measure_reads_only_task_config(tmp_path):
    out = tmp_path / "out"
    (out / "docs").mkdir(parents=True)
    (out / "docs" / "a.md").write_text("설치합니다. 실행합니다. 설정한다.\n", encoding="utf-8")
    m = R.measure(out, ["docs/a.md"], {"id": "x", "register": "hapnida", "output": "docs/a.md"})
    assert m["register"] == {"register": "hapnida", "match": 2, "sentences": 3, "share": 0.667}
    assert R.task_config({"files": "glossary"}).glossary_path is not None
    assert R.task_config({"id": "x"}).path is None


def test_prev_skill_arm_uses_old_rules(tmp_path):
    dest = R.prepare_plugin("skill-prev", tmp_path / "prev")
    assert "서술문은 한다체로 쓴다" in (dest / "skills" / "spec-writing" / "SKILL.md").read_text(encoding="utf-8")
    assert (dest / "linter" / "hangul_lint" / "cli.py").exists()


def test_register_judge_prompt_formats():
    text = J.REGISTER_PROMPT.format(task="과제", content="내용", a="A 문서", b="B 문서")
    assert "말투" in text and "A 문서" in text and "{" in text
    assert "말투" in J.summarize([], J.REGISTER_CRITERIA).splitlines()[0]
    assert J._avg([4, [5], None], 1) == [4.5]
