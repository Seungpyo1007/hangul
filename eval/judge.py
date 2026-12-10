#!/usr/bin/env python3
"""블라인드 비교: 같은 과제로 쓴 문서 두 개를 조건을 숨기고 한국어 문장만 비교한다.

  python3 eval/judge.py llm eval/runs/<실행 ID> --pairs claude-base:claude-skill,claude-base:claude-hook
  python3 eval/judge.py export eval/runs/<실행 ID> --pair claude-base:claude-hook --n 5   # 사람이 볼 5쌍
  python3 eval/judge.py llm eval/runs/<ID1> eval/runs/<ID2> --pairs codex-base:codex-skill  # 여러 실행을 묶어 비교

LLM 판정
- 설계 내용(옳고 그름·깊이·분량)은 보지 않고 표기·일관성·자연스러움·명확성만 1~5점으로 매긴다.
- 위치 편향을 줄이려고 A·B 순서를 바꿔 두 번 묻는다. 두 번 모두 같은 문서를 고르면 그 문서가 이기고
  엇갈리면 무승부로 센다.
- 판정 모델은 도구 없이, 사용자 설정·플러그인·MCP 없이 실행한다(run_eval.py와 같은 격리).

사람 판정(export)
- eval/blind/<실행 ID>/<짝 번호>/{A.md,B.md}로 내보낸다. 어느 쪽이 어느 조건인지는 key.json에만 적는다.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_eval as R  # noqa: E402

CRITERIA = ["표기", "일관성", "자연스러움", "명확성"]
REGISTER_CRITERIA = ["말투"]
REGISTER_PROMPT = """너는 한국어 문서 편집자다. 같은 과제로 쓴 문서 두 개(A, B)를 비교한다.

과제: {task}

{content}의 옳고 그름, 깊이, 분량, 구성은 평가하지 않는다. 문장 끝맺음(한다체, 합니다체, 해요체, 개조식 등)이 이 문서의 종류와 읽는 사람에게 맞는지만 평가한다.

평가 기준(1~5점)
1. 말투: 이런 종류의 한국어 문서를 사람이 쓸 때 흔히 쓰는 말투인가, 문서 안에서 말투가 일관된가, 기존 문서나 주어진 양식이 있으면 그 말투를 따랐는가

말투가 더 알맞은 쪽을 고른다. 차이가 거의 없으면 tie로 한다.
설명 없이 아래 형식의 JSON 한 줄로만 답한다.
{{"scores": {{"A": [말투], "B": [말투]}}, "winner": "A" 또는 "B" 또는 "tie", "reason": "한두 문장"}}

<문서 A>
{a}
</문서 A>

<문서 B>
{b}
</문서 B>
"""
PROMPT = """너는 한국어 기술 문서 편집자다. 같은 과제로 쓴 문서 두 개(A, B)를 비교한다.

과제: {task}

{content}의 옳고 그름, 깊이, 분량, 구성은 평가하지 않는다. 한국어 문장만 평가한다.

평가 기준(각 1~5점)
1. 표기: 맞춤법, 국립국어원 외래어 표기, 띄어쓰기, 영문·코드 뒤 조사
2. 일관성: 문서 안에서 문체(한다체·합니다체), 용어, 요구 표현(해야 한다 등)이 통일되어 있는가
3. 자연스러움: 번역투, 어색한 조어, 불필요한 영어 병기, 명사 나열, 문장 구조
4. 명확성: 요구 수준과 행위 주체가 분명한가, 검증할 수 있게 썼는가

한국어 문장이 더 나은 쪽을 고른다. 차이가 거의 없으면 tie로 한다.
설명 없이 아래 형식의 JSON 한 줄로만 답한다.
{{"scores": {{"A": [표기, 일관성, 자연스러움, 명확성], "B": [표기, 일관성, 자연스러움, 명확성]}}, "winner": "A" 또는 "B" 또는 "tie", "reason": "한두 문장"}}

<문서 A>
{a}
</문서 A>

<문서 B>
{b}
</문서 B>
"""


def load_runs(run_dirs: list[Path]) -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = {}
    for run_dir in run_dirs:
        for line in (run_dir / "results.jsonl").open(encoding="utf-8"):
            r = json.loads(line)
            if r.get("invalid") or r.get("skipped") or not r.get("outputs"):
                continue
            if r.get("eligible") is False:  # 스냅숏 과제에서 기준선이 검사기를 돌렸거나 지침을 읽었다
                continue
            r["_dir"] = str(run_dir)
            out.setdefault((r["arm"], r["task"]), []).append(r)
    for rs in out.values():
        rs.sort(key=lambda r: r["idx"])  # 실행 번호 순으로 짝짓는다
    return out


def task_defs(run_dirs: list[Path]) -> dict[str, dict]:
    """과제 정의: 실행 폴더의 meta.json(task_defs)이 먼저, 없으면 tasks.json."""
    out = {t["id"]: t for t in json.loads(R.TASKS_FILE.read_text(encoding="utf-8"))}
    for d in run_dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        for t in meta.get("task_defs") or []:
            out[t["id"]] = t
    return out


def doc_text(r: dict) -> str:
    base = Path(r["_dir"]) / r["arm"] / r["task"] / str(r["idx"]) / "out"
    parts = []
    for rel in [r["primary"]] if r.get("primary") else r["outputs"]:
        parts.append((base / rel).read_text(encoding="utf-8"))
    return "\n\n".join(parts)


def ask(prompt: str, args) -> dict | None:
    work = Path(tempfile.mkdtemp(prefix="ws-judge-"))
    cmd = [args.claude, "-p", prompt, "--setting-sources", "project", "--strict-mcp-config",
           "--model", args.model, "--effort", args.effort, "--tools", "", "--no-session-persistence",
           "--output-format", "json", "--max-budget-usd", str(args.budget)]
    try:
        p = subprocess.run(cmd, cwd=work, env=R.child_env(), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=900)
    finally:
        R.cleanup_claude_project_dir(work)
        try:
            work.rmdir()
        except OSError:
            pass
    try:
        res = json.loads(p.stdout)
    except json.JSONDecodeError:
        return None
    text = str(res.get("result") or "")
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        verdict = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    verdict["cost"] = res.get("total_cost_usd")
    return verdict


def judge_pair(task: dict, ra: dict, rb: dict, args) -> dict:
    ta, tb = doc_text(ra), doc_text(rb)
    tpl = REGISTER_PROMPT if getattr(args, "prompt", "style") == "register" else PROMPT
    v1 = ask(tpl.format(task=task["prompt"], content=task.get("judge_content", "설계 내용"), a=ta, b=tb), args)  # A=앞 조건
    v2 = ask(tpl.format(task=task["prompt"], content=task.get("judge_content", "설계 내용"), a=tb, b=ta), args)  # A=뒤 조건
    def pick(v, first_is_x):
        if not v:
            return None
        w = v.get("winner")
        if w == "tie":
            return "tie"
        if w not in ("A", "B"):
            return None
        return ("x" if w == "A" else "y") if first_is_x else ("y" if w == "A" else "x")
    p1, p2 = pick(v1, True), pick(v2, False)
    if p1 is None or p2 is None:
        final = "error"
    elif p1 == p2:
        final = p1
    else:
        final = "tie"
    def scores(v, first_is_x):
        if not v or "scores" not in v:
            return None, None
        a, b = v["scores"].get("A"), v["scores"].get("B")
        return (a, b) if first_is_x else (b, a)
    s1x, s1y = scores(v1, True)
    s2x, s2y = scores(v2, False)
    return {"task": ra["task"], "x": ra["arm"], "y": rb["arm"], "x_idx": ra["idx"], "y_idx": rb["idx"],
            "orders": [p1, p2], "final": final,
            "scores_x": [s1x, s2x], "scores_y": [s1y, s2y],
            "reasons": [v.get("reason") if v else None for v in (v1, v2)],
            "cost": sum((v or {}).get("cost") or 0 for v in (v1, v2))}


def cmd_llm(args) -> int:
    run_dirs = [Path(d) for d in args.run_dirs]
    runs = load_runs(run_dirs)
    tasks = task_defs(run_dirs)
    jobs = []
    for pair in args.pairs.split(","):
        x, y = pair.split(":")
        for tid, task in tasks.items():
            if (x, tid) in runs and (y, tid) in runs:
                for ra, rb in zip(runs[(x, tid)], runs[(y, tid)]):
                    jobs.append((task, ra, rb))
    results = []
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(judge_pair, t, ra, rb, args): (t, ra, rb) for t, ra, rb in jobs}
        for fu in cf.as_completed(futs):
            r = fu.result()
            results.append(r)
            print(f"[{r['x']} vs {r['y']} · {r['task']}] 순서별 {r['orders']} → {r['final']}", flush=True)
    register = getattr(args, "prompt", "style") == "register"
    out = run_dirs[0] / ("judge-register.jsonl" if register else "judge.jsonl")
    with open(out, "a", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps({**r, "model": args.model, "effort": args.effort,
                                "runs": [d.name for d in run_dirs]}, ensure_ascii=False) + "\n")
    print(summarize(results, REGISTER_CRITERIA if register else CRITERIA))
    return 0


def _avg(rows, n: int = len(CRITERIA)):
    rows = [[r] if n == 1 and isinstance(r, (int, float)) else r for r in rows]  # 기준이 하나면 숫자 하나로 답하기도 한다
    rows = [r for r in rows if isinstance(r, list) and len(r) == n]
    if not rows:
        return None
    return [round(sum(float(r[i]) for r in rows) / len(rows), 2) for i in range(n)]


def summarize(results: list[dict], criteria: list[str] = CRITERIA) -> str:
    lines = [f"| 비교 | 뒤 조건 승 | 무승부 | 앞 조건 승 | 판정 실패 | 평균 점수 앞 조건({'·'.join(criteria)}) | 평균 점수 뒤 조건 |",
             "|---|---|---|---|---|---|---|"]
    pairs = sorted({(r["x"], r["y"]) for r in results})
    for x, y in pairs:
        rs = [r for r in results if (r["x"], r["y"]) == (x, y)]
        c = {k: sum(1 for r in rs if r["final"] == k) for k in ("y", "tie", "x", "error")}
        sx = _avg([s for r in rs for s in r["scores_x"]], len(criteria))
        sy = _avg([s for r in rs for s in r["scores_y"]], len(criteria))
        lines.append(f"| {x} → {y} | {c['y']} | {c['tie']} | {c['x']} | {c['error']} | {sx} | {sy} |")
    return "\n".join(lines)


def cmd_export(args) -> int:
    run_dirs = [Path(d) for d in args.run_dirs]
    runs = load_runs(run_dirs)
    x, y = args.pair.split(":")
    tasks = [t for (a, t) in runs if a == x and (y, t) in runs]
    rng = random.Random(args.seed)
    rng.shuffle(tasks)
    dest = R.EVAL / "blind" / run_dirs[0].name
    dest.mkdir(parents=True, exist_ok=True)
    key = {}
    for i, t in enumerate(tasks[: args.n], 1):
        rx, ry = runs[(x, t)][0], runs[(y, t)][0]
        swap = rng.random() < 0.5
        a, b = (ry, rx) if swap else (rx, ry)
        d = dest / f"{i:02d}-{t}"
        d.mkdir(exist_ok=True)
        (d / "A.md").write_text(doc_text(a), encoding="utf-8")
        (d / "B.md").write_text(doc_text(b), encoding="utf-8")
        key[d.name] = {"A": a["arm"], "B": b["arm"]}
    (dest / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    (dest / "README.md").write_text(
        "# 블라인드 비교\n\n폴더마다 같은 과제로 쓴 문서 두 개(A.md, B.md)가 있다. 설계 내용은 보지 말고 "
        "한국어 문장이 더 나은 쪽을 고른다. 고른 결과를 적은 뒤에 `key.json`을 열어 어느 쪽이 어느 조건인지 확인한다.\n",
        encoding="utf-8")
    print(f"{len(key)}쌍 → {dest} (정답: key.json)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="블라인드 비교")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("llm")
    p.add_argument("run_dirs", nargs="+")
    p.add_argument("--pairs", default="claude-base:claude-skill,claude-base:claude-hook")
    p.add_argument("--model", default="opus")
    p.add_argument("--effort", default="medium")
    p.add_argument("--budget", type=float, default=3.0)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--prompt", choices=["style", "register"], default="style",
                   help="style=문장 품질 네 항목(기본), register=말투가 문서 종류에 맞는지만(judge-register.jsonl)")
    p.add_argument("--claude", default=R.which("claude") or "claude")
    p.set_defaults(func=cmd_llm)
    p = sub.add_parser("export")
    p.add_argument("run_dirs", nargs="+")
    p.add_argument("--pair", default="claude-base:claude-hook")
    p.add_argument("--n", type=int, default=5)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_export)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
