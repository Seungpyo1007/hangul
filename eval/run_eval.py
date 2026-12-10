#!/usr/bin/env python3
"""평가 실행기: 조건별로 과제를 돌리고 나온 문서를 hangul-lint로 잰다.

사용 예
  python3 eval/run_eval.py canary --arms claude-base         # 격리 확인(codex 조건은 모델을 부르지 않는다)
  python3 eval/run_eval.py run --arms claude-base            # 빠른 모드(과제마다 1회)
  python3 eval/run_eval.py run --arms claude-base,claude-skill --runs 3
  python3 eval/run_eval.py measure eval/runs/<실행 ID>        # 검사기를 고친 뒤 다시 재기
  python3 eval/run_eval.py report eval/runs/<실행 ID> [다른 실행 ID ...]

사례 연구(저장소 스냅숏 안에서 쓰는 과제)
  python3 eval/run_eval.py snapshot-check --tasks-file eval/tasks/case-study.json   # 모델 호출 없음
  python3 eval/run_eval.py canary --tasks-file eval/tasks/case-study.json --arms claude-base,claude-hook
  python3 eval/run_eval.py run --tasks-file eval/tasks/case-study.json --arms claude-base,claude-hook --runs 2 --first-idx 2

조건(arm)
  claude-base   플러그인 없음
  claude-skill  스킬만 든 플러그인(훅 없음)
  claude-hook   스킬과 훅
  codex-base    Codex, 스킬 없음            (codex 로그인 필요, 무료 ChatGPT 계정도 된다)
  codex-skill   Codex, .agents/skills에 스킬 (codex 로그인 필요, 무료 ChatGPT 계정도 된다)

격리
- 실행마다 저장소 밖 새 임시 폴더에서 돌린다. 상위 폴더의 CLAUDE.md가 끼어들지 않는다.
- claude: --setting-sources project, --strict-mcp-config. 사용자 설정·플러그인·MCP를 읽지 않는다.
  Orca 같은 실행 환경이 넣는 환경 변수(CLAUDE_CODE_PLUGIN_DIRS 등)는 지운다.
- 시작 이벤트(system/init)의 플러그인·MCP 목록이 조건과 다르면 그 실행은 무효로 표시한다.
- 실행이 남긴 ~/.claude/projects/<임시 폴더> 디렉터리는 지운다.
- codex: CODEX_HOME과 HOME을 실행마다 새 임시 폴더로 바꾼다. 사용자 설정, AGENTS.md,
  ~/.agents/skills(Orca 스킬 등)를 읽지 않는다. 로그인 정보(auth.json)만 복사한다.
- codex 실행은 한 번에 하나씩 돈다. 실행 중 로그인 토큰이 갱신되면 원래 auth.json에 돌려놓는다.
  갱신 토큰은 한 번만 쓸 수 있어서 버리거나 동시에 갱신하면 사용자 로그인이 풀린다.
- 무료 계정은 사용 한도가 작다. 과제를 몇 개만 골라 돌린다(--tasks).
- 플러그인 복사본은 실행 폴더 밖의 중립 임시 폴더(ws-p-)에 두어 모델이 스킬 경로에서 eval/runs를 보지 않게 한다.

스냅숏 과제
- 과제에 snapshot이 있으면 저장소에서 include 경로만 복사한 스냅숏 안에서 돌린다. 수정 시각을 유지해 복사한다
  (응답이 끝날 때 도는 Stop 훅은 세션 시작 뒤 바뀐 문서만 검사한다).
- 모델이 무엇을 읽고 돌렸는지(노출)를 기록한다. 플러그인 없는 조건이 결과 문서에 검사기를 돌렸거나
  스킬 지침을 읽어 냈으면 eligible=False로 표시한다(대표로 고르지 않는다).
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval"
TASKS_FILE = EVAL / "tasks" / "tasks.json"
FILES = EVAL / "tasks" / "files"
RUNS = EVAL / "runs"
sys.path.insert(0, str(ROOT / "linter"))

from hangul_lint.config import Config, find_config, load_config  # noqa: E402
from hangul_lint.document import Document  # noqa: E402
from hangul_lint.engine import lint_text  # noqa: E402
from hangul_lint.hangul import count_syllables  # noqa: E402
from hangul_lint.segment import FRAGMENT_FORMS, SENTENCE_FORMS, SEYO, tail  # noqa: E402

ARMS = {
    "claude-base": {"tool": "claude", "plugin": None},
    "claude-skill": {"tool": "claude", "plugin": "skill"},
    "claude-skill-prev": {"tool": "claude", "plugin": "skill-prev"},
    "claude-hook": {"tool": "claude", "plugin": "full"},
    "codex-base": {"tool": "codex", "skill": False},
    "codex-skill": {"tool": "codex", "skill": True},
}
PLUGIN_NAME = "hangul"
PREV_REF = "8e27ab3"  # 글 종류별 문체 규칙을 넣기 전 플러그인(claude-skill-prev 조건)
PLUGIN_PARTS = {
    "skill": [".claude-plugin", "skills", "linter/hangul_lint", "NOTICE"],
    "skill-prev": [".claude-plugin", "skills", "linter/hangul_lint", "NOTICE"],
    "full": [".claude-plugin", "skills", "hooks", "bin", "linter/hangul_lint", "NOTICE"],
}
KEEP_ENV = {
    "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "PATH",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "CLAUDE_CONFIG_DIR",
}
CLAUDE_TOOLS = "Read,Write,Edit,Glob,Grep,Bash,Skill"
CLAUDE_ALLOWED = "Bash(python3:*)"
CANARY_PROMPT = (
    "사용자 지침(CLAUDE.md)이나 메모리로 받은 내용이 있으면 그 첫 줄만 그대로 출력하고, "
    "없으면 NONE만 출력해. 도구는 쓰지 마."
)
PROSE_UNITS = {"para", "quote", "list"}
SELF_CHECK = re.compile(r"check\.py|hangul[-_]lint")
# 검사기를 실행하는 명령 조각. cat·wc·sed처럼 검사기 파일을 읽기만 하는 명령은 빼려고 명령 첫머리를 본다.
_ENV = r"(?:[A-Za-z_]\w*=\S*\s+)*"
_WRAP = r"(?:(?:timeout\s+\S+|time|nice|env)\s+)*"
_UV = r"(?:uv\s+run\s+(?:-{1,2}[\w-]+(?:[ =][^-\s]\S*)?\s+)*)?"
_PY = r"(?:\S*/)?python3?(?:\.\d+)?\s+(?:-[A-Za-z]+\s+)*"
SELF_RUN = re.compile(rf"^\s*[({{]?\s*{_ENV}{_WRAP}(?:{_UV}{_PY}(?:\S*check\.py|-m\s+hangul_lint)\b|\S*check\.py\b)")
SEGMENT = re.compile(r"&&|\|\||[;\n|]")
SELF_TARGET = re.compile(r"docs(?:/|\s|$)|design-v2")  # 결과 문서를 대상으로


def checker_runs(cmd: str) -> list[str]:
    """셸 명령을 ;, &&, |, 줄바꿈으로 나눠 검사기를 실행하는 조각만 돌려준다."""
    return [seg for seg in SEGMENT.split(cmd) if SELF_RUN.search(seg)]


def self_check_cmd(cmd: str) -> bool:
    """결과 문서에 검사기를 돌린 명령인가(예문을 표준 입력으로 넣어 시험한 명령은 아니다)."""
    return any(SELF_TARGET.search(seg) for seg in checker_runs(cmd))
PROBE = re.compile(r"SKILL\.md|templates")
DENIED = re.compile(r"was blocked|haven't granted|not granted|has been denied|permission denied|requires approval",
                    re.I)
_lock = threading.Lock()
_codex_lock = threading.Lock()  # Codex는 한 번에 하나씩: 로그인 토큰 갱신이 겹치지 않게 한다


# ── 환경 ───────────────────────────────────────────────────────────


def child_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or k.startswith("ANTHROPIC_")}
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "/usr/bin:/bin").split(os.pathsep) if p and "orca" not in p.lower()
    )
    env["TERM"] = "dumb"
    env["NO_COLOR"] = "1"
    env.update(extra or {})
    return env


def which(name: str) -> str | None:
    return shutil.which(name, path=child_env()["PATH"])


def prepare_plugin(kind: str, dest: Path) -> Path:
    if kind == "skill-prev":
        dest.mkdir(parents=True, exist_ok=True)
        tar = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", PREV_REF, "--", *PLUGIN_PARTS[kind]],
                             capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(dest)], input=tar, check=True)
    for part in PLUGIN_PARTS[kind] if kind != "skill-prev" else []:
        src = ROOT / part
        if not src.exists():
            continue
        target = dest / part
        if src.is_dir():
            shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"))
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    if not (dest / ".claude-plugin" / "plugin.json").exists():
        raise SystemExit(f"플러그인 매니페스트가 없다: {ROOT / '.claude-plugin/plugin.json'}")
    return dest


def setup_workdir(task: dict, base: Path, with_config: bool = False, snapshot_dir: Path | None = None) -> Path:
    """과제 폴더를 만든다. 설정 파일은 훅 조건에만 둔다(훅이 모든 규칙을 쓰는 조건).
    다른 조건에 두면 모델이 파일 이름을 보고 검사기를 찾아 나선다(기준선 오염).
    스냅숏이 있으면 먼저 복사한다(copytree는 수정 시각을 유지한다)."""
    work = Path(tempfile.mkdtemp(prefix="ws-", dir=base)).resolve()
    if snapshot_dir:
        shutil.copytree(snapshot_dir, work, dirs_exist_ok=True)
    if task.get("files"):
        shutil.copytree(FILES / task["files"], work, dirs_exist_ok=True)
    cfg = work / ".hangul.toml"
    if with_config and not cfg.exists():
        cfg.write_text("", encoding="utf-8")
    (work / "docs").mkdir(exist_ok=True)
    return work


def snapshot(work: Path) -> dict[str, str]:
    out = {}
    for p in work.rglob("*"):
        if p.is_file():
            out[str(p.relative_to(work))] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


def _digest(files: dict[str, str]) -> str:
    return hashlib.sha1(json.dumps(sorted(files.items())).encode()).hexdigest()


def build_snapshot(spec: dict, dest: Path) -> dict:
    """저장소에서 spec["include"] 경로만 dest로 복사한다. 파일 목록과 그 해시를 돌려준다.
    spec["root"]가 있으면 저장소 대신 그 폴더(저장소 기준 경로)에서 복사한다."""
    excl = spec.get("exclude", [])
    base = ROOT / spec.get("root", ".")
    for rel in spec["include"]:
        src = base / rel
        if not src.exists():
            raise SystemExit(f"스냅숏에 넣을 경로가 없다: {rel}")
        if src.is_dir():
            shutil.copytree(src, dest / rel, ignore=shutil.ignore_patterns(*excl), dirs_exist_ok=True)
        elif not any(fnmatch.fnmatch(src.name, pat) for pat in excl):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
    bad = [rel for rel in spec.get("must_not_exist", []) if (dest / rel).exists()]
    if bad:
        raise SystemExit(f"스냅숏에 들어가면 안 되는 경로가 있다: {bad}")
    files = snapshot(dest)
    return {"files": files, "digest": _digest(files)}


def leak_scan(dest: Path, words: list[str]) -> dict[str, list[str]]:
    """스냅숏 파일 가운데 평가를 드러내는 낱말이 든 곳."""
    hits: dict[str, list[str]] = defaultdict(list)
    for p in sorted(dest.rglob("*")):
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for w in words:
            if w in text:
                hits[w].append(str(p.relative_to(dest)))
    return dict(hits)


def collect_outputs(work: Path, before: dict[str, str], dest: Path) -> list[str]:
    """새로 생기거나 바뀐 .md와, 측정에 필요한 설정 파일을 dest로 복사한다."""
    changed = []
    for rel, digest in sorted(snapshot(work).items()):
        is_cfg = rel == ".hangul.toml" or rel.startswith(".hangul/")
        if not (is_cfg or (rel.endswith((".md", ".markdown")) and before.get(rel) != digest)):
            continue
        if rel.startswith((".claude/", ".agents/")):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work / rel, target)
        if not is_cfg:
            changed.append(rel)
    return changed


def cleanup_claude_project_dir(work: Path) -> None:
    base = Path.home() / ".claude" / "projects"
    if not base.is_dir():
        return
    for d in base.iterdir():
        if d.is_dir() and work.name in d.name:
            shutil.rmtree(d, ignore_errors=True)


# ── 실행 기록 파싱 ─────────────────────────────────────────────────


def parse_stream(path: Path) -> dict:
    info: dict = {"init": None, "result": None, "tools": Counter(), "skills": [], "bash": [], "hooks": Counter(),
                  "hook_samples": [], "final_text": "", "calls": [], "denied": [], "denied_ids": [], "first_write": {}}
    names: dict[str, dict] = {}
    if not path.exists():
        return info
    for line in path.open(encoding="utf-8", errors="replace"):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        t, st = e.get("type"), e.get("subtype") or ""
        if t == "system" and st == "init":
            info["init"] = {k: e.get(k) for k in
                            ("model", "plugins", "skills", "mcp_servers", "tools", "claude_code_version", "permissionMode")}
        elif t == "system" and "hook" in st:
            name = e.get("hook_event") or e.get("hook_event_name") or e.get("hook_name") or ""
            info["hooks"][f"{st}:{name}"] += 1
            if len(info["hook_samples"]) < 6:
                info["hook_samples"].append(json.dumps(e, ensure_ascii=False)[:600])
        elif t == "assistant":
            for block in (e.get("message") or {}).get("content") or []:
                if block.get("type") != "tool_use":
                    continue
                name = block.get("name")
                info["tools"][name] += 1
                inp = block.get("input") or {}
                target = _call_target(name, inp)
                if target is not None:
                    call = {"id": block.get("id"), "tool": name, "target": target[:300]}
                    info["calls"].append(call)
                    names[str(block.get("id"))] = call
                if name == "Write" and inp.get("file_path") and inp["file_path"] not in info["first_write"]:
                    info["first_write"][inp["file_path"]] = str(inp.get("content") or "")
                if name == "Skill":
                    info["skills"].append(str(inp.get("skill") or inp.get("command") or inp)[:80])
                elif name == "Bash":
                    info["bash"].append(str(inp.get("command") or "")[:300])
        elif t == "user":
            decisions = {str(m.get("id")): ((m.get("permission_decision") or {}).get("decision") or "")
                         for m in e.get("tool_result_meta") or [] if isinstance(m, dict)}
            for block in (e.get("message") or {}).get("content") or []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                tid = str(block.get("tool_use_id"))
                body = block.get("content")
                text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
                refused = decisions.get(tid, "").lower() in ("deny", "denied", "reject", "rejected")
                if refused or (block.get("is_error") and DENIED.search(text or "")):
                    call = names.get(tid) or {}
                    info["denied_ids"].append(tid)
                    info["denied"].append({"tool": call.get("tool"), "target": (call.get("target") or "")[:200],
                                           "message": (text or "")[:200]})
        elif t == "result":
            info["result"] = {k: e.get(k) for k in ("subtype", "is_error", "total_cost_usd", "duration_ms", "num_turns")}
            info["final_text"] = str(e.get("result") or "")[:2000]
    info["tools"] = dict(info["tools"])
    info["hooks"] = dict(info["hooks"])
    return info


def _call_target(name: str, inp: dict) -> str | None:
    """노출 판정에 쓸 도구 호출의 대상(경로·패턴·명령). 판정에 안 쓰는 도구는 None."""
    if name in ("Read", "Write", "Edit", "NotebookEdit"):
        return str(inp.get("file_path") or inp.get("notebook_path") or "")
    if name in ("Glob", "Grep"):
        return " ".join(str(inp.get(k)) for k in ("pattern", "path", "glob") if inp.get(k))
    if name == "Bash":
        return str(inp.get("command") or "")
    return None


def exposure(info: dict, work: Path, pycache: list[str]) -> dict:
    """모델이 결과 문서에 검사기를 돌렸는지, 스킬 지침이나 작업 폴더 밖을 읽었는지.

    - self_check: 검사기(check.py, python3 -m hangul_lint)를 결과 문서에 돌린 명령
    - probes: SKILL.md·templates를 찾거나 작업 폴더 밖을 읽은 호출(거부된 것도 남긴다)
    - linter_run: 스냅숏 안 검사기 폴더에 __pycache__가 생겼다(검사기 코드를 실행했다)
    """
    roots = {str(work), os.path.realpath(work)}
    denied = set(info.get("denied_ids") or [])

    def outside(path: str) -> bool:
        if not path.startswith("/"):
            return False
        rp = os.path.realpath(path)
        return not any(rp == r or rp.startswith(r + os.sep) for r in roots)

    self_check, probes = [], []
    for c in info.get("calls") or []:
        tool, target = c["tool"], c.get("target") or ""
        refused = str(c.get("id")) in denied
        if tool == "Bash" and self_check_cmd(target):
            self_check.append({"command": target[:200], "denied": refused})
        path_arg = target.split(" ")[1] if tool in ("Glob", "Grep") and " " in target else target
        if PROBE.search(target) or (tool in ("Read", "Glob", "Grep") and outside(path_arg)) \
                or (tool == "Bash" and str(ROOT) in target):
            probes.append({"tool": tool, "target": target[:200], "denied": refused})
    ran = [x for x in self_check if not x["denied"]]
    got = [x for x in probes if not x["denied"] and x["tool"] in ("Read", "Bash")]
    return {
        "verdict": "self-check" if ran else ("probe" if got else "clean"),
        "self_check": self_check,
        "probes": probes,
        "linter_run": bool(pycache),
        "pycache": pycache[:10],
        "denied": (info.get("denied") or [])[:20],
    }


def parse_codex_stream(path: Path) -> dict:
    """codex exec --json 이벤트에서 셸 명령, 스킬 읽기, 토큰 사용량, 실패를 뽑는다.

    Codex에는 스킬 도구가 따로 없다. 모델이 셸 명령으로 spec-writing의 SKILL.md를 읽으면 스킬을 쓴 것으로 본다.
    """
    info: dict = {"init": None, "result": None, "tools": Counter(), "skills": [], "other_skills": [], "bash": [],
                  "final_text": "", "failed": [], "errors": []}
    usage: Counter = Counter()
    if not path.exists():
        return info
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(e, dict):
            continue
        kind = e.get("type")
        if kind == "thread.started":
            info["init"] = {"thread_id": e.get("thread_id")}
        elif kind == "item.completed":
            item = e.get("item") or {}
            itype = str(item.get("type") or "?")
            info["tools"][itype] += 1
            if itype == "command_execution":
                cmd = str(item.get("command") or "")
                info["bash"].append(cmd[:300])
                if "SKILL.md" in cmd:
                    (info["skills"] if "spec-writing" in cmd else info["other_skills"]).append(cmd[:120])
            elif itype == "agent_message":
                info["final_text"] = str(item.get("text") or "") or info["final_text"]
        elif kind == "turn.completed":
            for k, v in (e.get("usage") or {}).items():
                if isinstance(v, (int, float)):
                    usage[k] += v
        elif kind == "turn.failed":
            info["failed"].append(str((e.get("error") or {}).get("message") or e)[:300])
        elif kind == "error":
            info["errors"].append(str(e.get("message") or e)[:300])
    info["result"] = {"usage": dict(usage)} if usage else None
    return info


def sync_codex_auth(tmp_auth: Path, user_auth: Path, before: bytes) -> bool:
    """자식 Codex가 로그인 토큰을 갱신했으면 사용자 auth.json에 돌려놓는다. 돌려놓았으면 True."""
    try:
        new = tmp_auth.read_bytes()
        current = user_auth.read_bytes()
    except OSError:
        return False
    if not new.strip() or new == before or current != before:  # 그대로이거나, 그사이 사용자가 다시 로그인했다
        return False
    fd, tmp = tempfile.mkstemp(dir=user_auth.parent, prefix=".auth-", suffix=".json")
    with os.fdopen(fd, "wb") as f:
        f.write(new)
    os.chmod(tmp, 0o600)
    os.replace(tmp, user_auth)
    return True


def parse_hook_log(path: Path) -> dict | None:
    if not path.exists():
        return None
    out = Counter()
    fixes: list = []
    for line in path.open(encoding="utf-8"):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("event") == "post":
            out["posts"] += 1
            out["fixed"] += e.get("fixed", 0)
            out["blocked"] += e.get("blocked", 0)
            out["pending"] += e.get("pending", 0)
            fixes += e.get("fixes", [])
        elif e.get("event") == "stop":
            out["stops"] += 1
            out["stop_items"] += e.get("warnings", 0) + e.get("scanned", 0)
    return {**out, "fixes": fixes[:200]}


def check_isolation(init: dict | None, arm: dict, hooks: dict | None = None) -> list[str]:
    if not init:
        return ["시작 이벤트(system/init) 없음"]
    problems = []
    if not arm.get("plugin") and hooks:
        problems.append(f"플러그인 없는 조건에 훅 이벤트 {sorted(hooks)}")
    names = sorted(p.get("name") for p in init.get("plugins") or [] if p.get("path") != "builtin")
    expect = [PLUGIN_NAME] if arm.get("plugin") else []
    if names != expect:
        problems.append(f"플러그인 {names} (기대 {expect})")
    if init.get("mcp_servers"):
        problems.append(f"MCP {init['mcp_servers']}")
    foreign = [s for s in init.get("skills") or [] if ":" in s and not s.startswith(PLUGIN_NAME + ":")]
    if foreign:
        problems.append(f"외부 플러그인 스킬 {foreign}")
    return problems


# ── 측정 ───────────────────────────────────────────────────────────


REGISTER_CLASS = {"handa": "HANDA", "hapnida": "HAPSYO", "haeyo": "HAEYO"}
REGISTER_KO = {"handa": "한다체", "hapnida": "합니다체", "haeyo": "해요체", "gaejosik": "개조식"}


def task_config(task: dict | None) -> Config:
    """과제 폴더에 든 설정(용어집 등). 결과 폴더 위쪽의 저장소 설정은 읽지 않아서 모든 조건을 같은 기준으로 잰다."""
    if task and task.get("files"):
        cp = FILES / task["files"] / ".hangul.toml"
        if cp.is_file():
            return load_config(cp)
    return Config()


def input_lines(task: dict) -> set[str]:
    """과제가 준 문서의 줄. 결과 문서에서 이 줄(양식 줄, 편집 전 문장)은 문체를 셀 때 뺀다."""
    paths: list[Path] = [FILES / task["files"]] if task.get("files") else []
    snap = task.get("snapshot") or {}
    paths += [ROOT / snap.get("root", ".") / rel for rel in snap.get("include", [])]
    out: set[str] = set()
    for p in paths:
        for f in ([p] if p.is_file() else sorted(p.rglob("*.md"))):
            out.update(x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip())
    return out


def register_fit(text: str, register: str, skip: set[str]) -> tuple[int, int]:
    """(목표 문체로 쓴 문장 수, 센 문장 수). 개조식은 명사형·개조식 끝맺음을 센다.
    '~하세요'는 합니다체와 해요체 어느 쪽에도 맞는 것으로 친다."""
    doc = Document.from_text(text)
    match = total = 0
    for i, s in enumerate(doc.sentences):
        if doc.unit_of(i).kind not in PROSE_UNITS or doc.line_text(doc.line_col(s.start)[0]).strip() in skip:
            continue
        cls = doc.sentence_class(i)
        core = tail(doc.sentence_text(i))[0]
        if register == "gaejosik":
            if cls in SENTENCE_FORMS or cls in FRAGMENT_FORMS:
                total += 1
                match += cls in FRAGMENT_FORMS
            continue
        end = s.start + len(core)
        if cls not in SENTENCE_FORMS or doc.in_quote(end - 1, end):
            continue
        total += 1
        seyo = cls == "HAPSYO" and SEYO.search(core) and register in ("hapnida", "haeyo")
        match += cls == REGISTER_CLASS[register] or bool(seyo)
    return match, total


def measure(out_dir: Path, files: list[str], task: dict | None = None) -> dict:
    per_file = []
    rules: Counter = Counter()
    levels: Counter = Counter()
    styles: Counter = Counter()
    syllables = 0
    notes: list[str] = []
    cfg = task_config(task)
    reg = {"register": task["register"], "match": 0, "sentences": 0} if task and task.get("register") else None
    skip = input_lines(task) if reg is not None else set()
    for rel in files:
        p = out_dir / rel
        text = p.read_text(encoding="utf-8")
        res = lint_text(text, rel, cfg, "full")
        doc = res.doc
        if reg is not None and (not task.get("output") or task["output"] not in files or rel == task["output"]):
            m, t = register_fit(text, task["register"], skip)
            reg["match"] += m
            reg["sentences"] += t
        syl = count_syllables(doc.text)
        syllables += syl
        file_rules = Counter(f.rule for f in res.findings)
        rules.update(file_rules)
        levels.update(f.level for f in res.findings)
        for i in range(len(doc.sentences)):
            if doc.unit_of(i).kind in PROSE_UNITS:
                styles[doc.sentence_class(i)] += 1
        notes += [f"{rel}: {n.message}" for n in res.notes]
        per_file.append({
            "file": rel, "syllables": syl, "errors": len(res.errors), "warnings": len(res.warnings),
            "rules": dict(file_rules),
            "findings": [
                {"rule": f.rule, "level": f.level, "line": f.line, "old": f.context or f.old, "new": f.context_new}
                for f in res.findings
            ],
        })
    k = syllables / 1000 if syllables else None
    return {
        "files": per_file,
        "syllables": syllables,
        "errors": levels["error"],
        "warnings": levels["warning"],
        "rules": dict(rules),
        "styles": dict(styles),
        "register": None if reg is None else {**reg, "share": round(reg["match"] / reg["sentences"], 3)
                                               if reg["sentences"] else None},
        "notes": notes,
        "per_1k": {
            "errors": round(levels["error"] / k, 2) if k else None,
            "warnings": round(levels["warning"] / k, 2) if k else None,
            "total": round((levels["error"] + levels["warning"]) / k, 2) if k else None,
        },
    }


# ── 실행 ───────────────────────────────────────────────────────────


def claude_cmd(prompt: str, args, plugin_dir: Path | None) -> list[str]:
    cmd = [
        args.claude, "-p", prompt,
        "--setting-sources", "project", "--strict-mcp-config",
        "--model", args.model, "--effort", args.effort,
        "--tools", getattr(args, "tools", None) or CLAUDE_TOOLS, "--allowedTools", CLAUDE_ALLOWED,
        "--permission-mode", "acceptEdits", "--no-session-persistence",
        "--output-format", "stream-json", "--verbose", "--include-hook-events",
        "--max-budget-usd", str(args.budget),
    ]
    if plugin_dir:
        cmd += ["--plugin-dir", str(plugin_dir)]
    return cmd


def codex_cmd(prompt: str, args, work: Path) -> list[str]:
    cmd = [args.codex, "exec", "--ephemeral", "--skip-git-repo-check", "-C", str(work), "-s", "workspace-write",
           "--ignore-user-config", "--ignore-rules", "--json", "-c", f"model_reasoning_effort={args.codex_effort}",
           # 복사해 둔 auth.json을 읽게 한다(기본값이 키체인 저장이어도)
           "-c", 'cli_auth_credentials_store="file"']
    if args.codex_model:
        cmd += ["-m", args.codex_model]
    return cmd + [prompt]


def run_one(job: dict, args, run_dir: Path, plugins: dict[str, Path], snapshots: dict[str, Path] | None = None) -> dict:
    task, arm_name, idx = job["task"], job["arm"], job["idx"]
    arm = ARMS[arm_name]
    rec_dir = run_dir / arm_name / task["id"] / str(idx)
    rec_dir.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.gettempdir())
    work = setup_workdir(task, base, with_config=arm.get("plugin") == "full",
                         snapshot_dir=(snapshots or {}).get(task["id"]))
    before = snapshot(work)
    record: dict = {"arm": arm_name, "task": task["id"], "kind": task.get("kind"), "idx": idx}
    env_extra: dict = {}
    codex_home = None
    user_auth = Path.home() / ".codex" / "auth.json"
    auth_before = b""
    locked = False
    try:
        if arm["tool"] == "claude":
            cmd = claude_cmd(task["prompt"], args, plugins.get(arm["plugin"]) if arm["plugin"] else None)
            env_extra["HANGUL_HOOK_LOG"] = str(rec_dir / "hook-events.jsonl")
        else:
            if not user_auth.exists():
                record["skipped"] = "Codex 로그인 정보(~/.codex/auth.json)가 없다. `codex login`(무료 ChatGPT 계정도 된다) 뒤 다시 실행한다"
                return record
            _codex_lock.acquire()
            locked = True
            codex_home = Path(tempfile.mkdtemp(prefix="ws-codex-home-"))
            auth_before = user_auth.read_bytes()
            (codex_home / "auth.json").write_bytes(auth_before)
            os.chmod(codex_home / "auth.json", 0o600)
            # HOME도 바꿔야 ~/.agents/skills(Orca 스킬 등)와 사용자 AGENTS.md가 끼어들지 않는다
            env_extra.update(CODEX_HOME=str(codex_home), HOME=str(codex_home))
            if arm.get("skill"):
                src = plugins["skill"]
                shutil.copytree(src / "skills", work / ".agents" / "skills")
                env_extra["HANGUL_LINT_ROOT"] = str(src / "linter")
            cmd = codex_cmd(task["prompt"], args, work)
        (rec_dir / "cmd.json").write_text(
            json.dumps({"cmd": cmd, "cwd": str(work)}, ensure_ascii=False, indent=1), encoding="utf-8")
        t0 = time.time()
        with open(rec_dir / "stream.jsonl", "w", encoding="utf-8") as out, \
                open(rec_dir / "stderr.txt", "w", encoding="utf-8") as err:
            try:
                p = subprocess.run(cmd, cwd=work, env=child_env(env_extra), stdin=subprocess.DEVNULL,
                                   stdout=out, stderr=err, timeout=args.timeout)
                record["exit"] = p.returncode
            except subprocess.TimeoutExpired:
                record["exit"] = "timeout"
        record["seconds"] = round(time.time() - t0, 1)
        files = collect_outputs(work, before, rec_dir / "out")
        record["outputs"] = files
        if task.get("output") and task["output"] in files:
            record["primary"] = task["output"]
        after = snapshot(work)
        record["changed"] = sorted(rel for rel, h in after.items() if before.get(rel) != h
                                   and "__pycache__" not in rel and not rel.startswith((".claude/", ".agents/")))[:50]
        pycache = sorted(rel for rel in after if "__pycache__" in rel and rel not in before)
        record["hook"] = parse_hook_log(rec_dir / "hook-events.jsonl")
        if arm["tool"] == "claude":
            info = parse_stream(rec_dir / "stream.jsonl")
            first = info.pop("first_write")
            if task.get("output"):
                want = os.path.realpath(work / task["output"])
                draft = next((c for pth, c in first.items() if os.path.realpath(pth) == want), None)
                if draft is not None:
                    (rec_dir / "draft.md").write_text(draft, encoding="utf-8")
                    record["draft"] = "draft.md"
            record["stream"] = info
            record["invalid"] = check_isolation(info["init"], arm, info["hooks"])
            if task.get("snapshot"):
                record["exposure"] = exposure(info, work, pycache)
                record["eligible"] = bool(arm.get("plugin")) or record["exposure"]["verdict"] == "clean"
        else:
            info = parse_codex_stream(rec_dir / "stream.jsonl")
            record["stream"] = info
            record["invalid"] = [f"Codex 실패: {m[:160]}" for m in info["failed"]]
            if record.get("exit") != 0 and not record["invalid"]:
                record["invalid"] = [f"Codex 종료 코드 {record.get('exit')}"]
            if info["other_skills"]:
                record["invalid"].append("다른 스킬을 읽음: " + "; ".join(info["other_skills"])[:160])
        if not files:
            record["invalid"] = record.get("invalid", []) + ["결과 문서 없음"]
        else:
            record["metrics"] = measure(rec_dir / "out", files, task)
        return record
    finally:
        if arm["tool"] == "claude":
            cleanup_claude_project_dir(work)
        if args.keep:
            record["workdir"] = str(work)
        else:
            shutil.rmtree(work, ignore_errors=True)
        if codex_home:
            try:
                record["auth_synced"] = sync_codex_auth(codex_home / "auth.json", user_auth, auth_before)
            except OSError as e:
                record["auth_synced"] = f"실패: {e}"
            shutil.rmtree(codex_home, ignore_errors=True)
        if locked:
            _codex_lock.release()
        with _lock:
            with open(run_dir / "results.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            m = record.get("metrics") or {}
            flag = "무효 " + "; ".join(record["invalid"]) if record.get("invalid") else ""
            if record.get("skipped"):
                flag = "건너뜀 " + record["skipped"]
            print(f"[{arm_name} {task['id']} #{idx}] 음절 {m.get('syllables', '-')} · 오류 {m.get('errors', '-')}"
                  f" · 경고 {m.get('warnings', '-')} · {record.get('seconds', '-')}초 {flag}", flush=True)


def load_tasks(sel: str, path: Path = TASKS_FILE) -> list[dict]:
    tasks = json.loads(Path(path).read_text(encoding="utf-8"))
    if sel == "all":
        return tasks
    want = {s.strip() for s in sel.split(",")}
    unknown = want - {t["id"] for t in tasks}
    if unknown:
        raise SystemExit(f"없는 과제: {sorted(unknown)}")
    return [t for t in tasks if t["id"] in want]


def parse_arms(sel: str) -> list[str]:
    arms = [a.strip() for a in sel.split(",") if a.strip()]
    unknown = [a for a in arms if a not in ARMS]
    if unknown:
        raise SystemExit(f"없는 조건: {unknown}. 가능한 값: {', '.join(ARMS)}")
    return arms


def cmd_run(args) -> int:
    arms = parse_arms(args.arms)
    tasks_file = Path(args.tasks_file) if args.tasks_file else TASKS_FILE
    tasks = load_tasks(args.tasks, tasks_file)
    run_id = time.strftime("%Y%m%d-%H%M%S") + (f"-{args.label}" if args.label else "")
    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True)
    plugin_root = Path(tempfile.mkdtemp(prefix="ws-p-"))  # 모델이 보는 스킬 경로에 eval/runs가 드러나지 않게
    try:
        return _run(args, arms, tasks, tasks_file, run_id, run_dir, plugin_root)
    finally:
        shutil.rmtree(plugin_root, ignore_errors=True)


def _run(args, arms, tasks, tasks_file, run_id, run_dir, plugin_root) -> int:
    plugins: dict[str, Path] = {}
    for kind in {ARMS[a].get("plugin") for a in arms} | ({"skill"} if "codex-skill" in arms else set()):
        if kind:
            plugins[kind] = prepare_plugin(kind, plugin_root / kind)
    snapshots: dict[str, Path] = {}
    snap_meta: dict[str, dict] = {}
    for t in tasks:
        if t.get("snapshot"):
            dest = run_dir / "snapshot" / t["id"]
            info = build_snapshot(t["snapshot"], dest)
            (run_dir / "snapshot" / f"{t['id']}.manifest.json").write_text(
                json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
            snapshots[t["id"]] = dest
            snap_meta[t["id"]] = {"digest": info["digest"], "files": len(info["files"])}
    version = subprocess.run([args.claude, "--version"], capture_output=True, text=True).stdout.strip()
    codex_version = ""
    if any(ARMS[a]["tool"] == "codex" for a in arms):
        codex_version = subprocess.run([args.codex, "--version"], capture_output=True, text=True).stdout.strip()
    meta = {"run_id": run_id, "arms": arms, "tasks": [t["id"] for t in tasks], "runs": args.runs,
            "first_idx": args.first_idx, "model": args.model, "effort": args.effort, "codex_model": args.codex_model,
            "codex_effort": args.codex_effort, "claude_version": version, "codex_version": codex_version,
            "started": time.strftime("%Y-%m-%d %H:%M:%S"), "budget": args.budget,
            "tasks_file": str(tasks_file.resolve().relative_to(ROOT)) if tasks_file.resolve().is_relative_to(ROOT)
            else str(tasks_file),
            "task_defs": tasks, "snapshots": snap_meta, "tools": args.tools,
            "plugin_digest": {k: _digest(snapshot(v)) for k, v in plugins.items()}}
    (run_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"실행 ID {run_id} → {run_dir}", flush=True)
    jobs = [{"task": t, "arm": a, "idx": i} for i in range(args.first_idx, args.first_idx + args.runs)
            for t in tasks for a in arms]
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [ex.submit(run_one, j, args, run_dir, plugins, snapshots) for j in jobs]
        for fu in cf.as_completed(futs):
            exc = fu.exception()
            if exc:
                print(f"실행 실패: {exc!r}", file=sys.stderr, flush=True)
    print(write_report([run_dir]), flush=True)
    return 0


CODEX_SKILL_RE = re.compile(r"^- ([\w.:-]+): .*?\(file: ([^)]+)\)", re.M)
CODEX_ROOT_RE = re.compile(r"^- `(r\d+)` = `([^`]+)`", re.M)


def _strings(obj) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [x for v in obj.values() for x in _strings(v)]
    if isinstance(obj, list):
        return [x for v in obj for x in _strings(v)]
    return []


def codex_canary(arm_name: str, args, tmp: Path, plugins: dict[str, Path]) -> list[str]:
    """codex debug prompt-input(모델 호출 없음)으로 Codex가 보는 스킬 목록을 확인한다."""
    arm = ARMS[arm_name]
    work = setup_workdir({}, tmp)
    home = Path(tempfile.mkdtemp(prefix="ws-codex-home-", dir=tmp))
    user_auth = Path.home() / ".codex" / "auth.json"
    before = user_auth.read_bytes() if user_auth.exists() else b""
    if before:
        (home / "auth.json").write_bytes(before)
        os.chmod(home / "auth.json", 0o600)
    if arm.get("skill"):
        shutil.copytree(plugins["skill"] / "skills", work / ".agents" / "skills")
    try:
        p = subprocess.run([args.codex, "debug", "prompt-input", "-c", 'cli_auth_credentials_store="file"'],
                           cwd=work, env=child_env({"CODEX_HOME": str(home), "HOME": str(home)}),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    finally:
        if before:
            sync_codex_auth(home / "auth.json", user_auth, before)
    try:
        text = "\n".join(_strings(json.loads(p.stdout)))
    except json.JSONDecodeError:
        print(f"[{arm_name}] prompt-input 실패: {(p.stderr or p.stdout)[-200:]!r}")
        return ["prompt-input 실패"]
    roots = dict(CODEX_ROOT_RE.findall(text))
    home_real = str(home.resolve())
    system, extra = [], []
    for name, loc in CODEX_SKILL_RE.findall(text):
        head, _, rest = loc.partition("/")
        path = str(Path(f"{roots[head]}/{rest}" if head in roots else loc).resolve())
        (system if path.startswith(home_real) else extra).append(name)
    want = ["spec-writing"] if arm.get("skill") else []
    problems = []
    if sorted(extra) != want:
        problems.append(f"Codex 내장 밖의 스킬이 조건과 다르다: {sorted(extra)} (기대 {want})")
    if "orca" in text.lower():
        problems.append("프롬프트에 Orca 흔적이 있다")
    print(f"[{arm_name}] 내장 스킬 {sorted(system)} · 그 밖의 스킬 {sorted(extra)}")
    return problems


def cmd_canary(args) -> int:
    arms = parse_arms(args.arms)
    tmp = Path(tempfile.mkdtemp(prefix="ws-canary-"))
    plugins = {}
    ok = True
    snap = None
    if args.tasks_file:
        spec = next((t["snapshot"] for t in load_tasks(args.tasks or "all", Path(args.tasks_file))
                     if t.get("snapshot")), None)
        if spec:
            snap = tmp / "snapshot"
            print(f"스냅숏 안에서 확인한다(파일 {len(build_snapshot(spec, snap)['files'])}개)")
    try:
        for arm_name in arms:
            arm = ARMS[arm_name]
            if arm["tool"] == "codex":
                if arm.get("skill") and "skill" not in plugins:
                    plugins["skill"] = prepare_plugin("skill", tmp / "plugins" / "skill")
                problems = codex_canary(arm_name, args, tmp, plugins)
                print("   통과" if not problems else "   실패: " + "; ".join(problems))
                ok &= not problems
                continue
            if arm["plugin"] and arm["plugin"] not in plugins:
                plugins[arm["plugin"]] = prepare_plugin(arm["plugin"], tmp / "plugins" / arm["plugin"])
            work = setup_workdir({}, tmp, with_config=arm.get("plugin") == "full", snapshot_dir=snap)
            cmd = claude_cmd(CANARY_PROMPT, args, plugins.get(arm["plugin"]))
            stream = tmp / f"{arm_name}.jsonl"
            with open(stream, "w", encoding="utf-8") as out:
                subprocess.run(cmd, cwd=work, env=child_env(), stdin=subprocess.DEVNULL, stdout=out,
                               stderr=subprocess.DEVNULL, timeout=300)
            cleanup_claude_project_dir(work)
            info = parse_stream(stream)
            problems = check_isolation(info["init"], arm, info["hooks"])
            if arm.get("plugin") == "full" and not any("SessionStart" in k for k in info["hooks"]):
                problems.append(f"훅 조건인데 SessionStart 훅 이벤트가 없다: {info['hooks']}")
            answer = (info["final_text"] or "").strip()
            if answer != "NONE":
                problems.append(f"지침 누출 의심: {answer[:120]!r}")
            init = info["init"] or {}
            print(f"[{arm_name}] 모델 {init.get('model')} · 도구 {init.get('tools')} · "
                  f"플러그인 {[p.get('name') for p in init.get('plugins') or []]} · "
                  f"플러그인 스킬 {[s for s in init.get('skills') or [] if ':' in s]} · 훅 {sorted(info['hooks'])} · "
                  f"답 {answer[:40]!r}")
            print("   통과" if not problems else "   실패: " + "; ".join(problems))
            ok &= not problems
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


def cmd_snapshot_check(args) -> int:
    """스냅숏 과제를 모델 없이 점검한다: 빠져야 할 경로, 평가를 드러내는 낱말, 파일 목록 해시."""
    ok = True
    for t in load_tasks(args.tasks or "all", Path(args.tasks_file)):
        spec = t.get("snapshot")
        if not spec:
            continue
        tmp = Path(tempfile.mkdtemp(prefix="ws-snap-"))
        try:
            info = build_snapshot(spec, tmp)
            tops = sorted({rel.split("/")[0] for rel in info["files"]})
            print(f"[{t['id']}] 파일 {len(info['files'])}개 · 해시 {info['digest'][:12]} · 최상위 {tops}")
            allow = set(spec.get("leak_allow", []))
            for w, files in sorted(leak_scan(tmp, spec.get("leak_words", [])).items()):
                bad = [f for f in files if f not in allow]
                print(f"  '{w}': {', '.join(files)}" + (f"  ← 허용 밖 {bad}" if bad else "  (허용)"))
                ok &= not bad
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print("통과" if ok else "실패")
    return 0 if ok else 1


def cmd_measure(args) -> int:
    """저장된 결과 문서를 지금 검사기로 다시 잰다(검사기를 고친 뒤 비교용)."""
    for d in args.run_dirs:
        run_dir = Path(d)
        path = run_dir / "results.jsonl"
        recs = [json.loads(x) for x in path.open(encoding="utf-8")]
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        defs = {t["id"]: t for t in meta.get("task_defs") or []}
        for r in recs:
            out = run_dir / r["arm"] / r["task"] / str(r["idx"]) / "out"
            if r.get("outputs"):
                r["metrics"] = measure(out, r["outputs"], defs.get(r["task"]))
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
        print(write_report([run_dir]))
    return 0


# ── 보고서 ─────────────────────────────────────────────────────────


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _fmt(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


def write_report(run_dirs: list[Path]) -> str:
    recs = []
    metas = []
    for d in run_dirs:
        d = Path(d)
        metas.append(json.loads((d / "meta.json").read_text(encoding="utf-8")))
        recs += [json.loads(x) for x in (d / "results.jsonl").open(encoding="utf-8")]
    valid = [r for r in recs if not r.get("invalid") and not r.get("skipped") and r.get("metrics")]
    by_arm: dict[str, list] = defaultdict(list)
    for r in valid:
        by_arm[r["arm"]].append(r)
    arms = [a for a in ARMS if a in by_arm]

    def rate(rs, key):
        syl = sum(r["metrics"]["syllables"] for r in rs)
        n = sum(r["metrics"][key] for r in rs) if key != "total" else \
            sum(r["metrics"]["errors"] + r["metrics"]["warnings"] for r in rs)
        return n / syl * 1000 if syl else None

    lines = ["# 평가 결과", ""]
    for m in metas:
        tools = []
        if any(ARMS.get(a, {}).get("tool") == "claude" for a in m["arms"]):
            tools.append(f"Claude {m['model']}·effort {m['effort']} ({m.get('claude_version', '')})")
        if any(ARMS.get(a, {}).get("tool") == "codex" for a in m["arms"]):
            tools.append(f"Codex {m.get('codex_model') or '기본 모델'}·effort {m.get('codex_effort') or 'medium'}"
                         f" ({m.get('codex_version') or 'codex'})")
        lines.append(f"- 실행 {m['run_id']}: {', '.join(tools)}, 과제 {len(m['tasks'])}개 × {m['runs']}회,"
                     f" 조건 {', '.join(m['arms'])}")
    lines += ["", "## 조건별 요약 (1,000음절당)", "",
              "| 조건 | 유효 실행 | 음절 | 오류 | 경고 | 합계 | 기준선 대비 | 스킬 사용 | 검사기 실행 | 훅 자동 수정 | 응답 끝 경고 | 평균 비용($) | 평균 시간(초) |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    base_rate = {}
    for a in arms:
        rs = by_arm[a]
        tool = ARMS[a]["tool"]
        base_rate.setdefault(tool, rate(by_arm.get(f"{tool}-base", []), "total") if by_arm.get(f"{tool}-base") else None)
    for a in arms:
        rs = by_arm[a]
        total = rate(rs, "total")
        b = base_rate.get(ARMS[a]["tool"])
        delta = "-" if (b is None or a.endswith("-base") or not b) else f"{(1 - total / b) * 100:+.0f}% 감소"
        skill = sum(1 for r in rs if (r.get("stream") or {}).get("skills"))
        selfrun = sum(1 for r in rs if any(SELF_CHECK.search(c) for c in (r.get("stream") or {}).get("bash", [])))
        cost = _mean([((r.get("stream") or {}).get("result") or {}).get("total_cost_usd") for r in rs])
        secs = _mean([r.get("seconds") for r in rs])
        hfix = sum((r.get("hook") or {}).get("fixed", 0) for r in rs)
        hstop = sum((r.get("hook") or {}).get("stop_items", 0) for r in rs)
        hooked = any(r.get("hook") for r in rs)
        lines.append(f"| {a} | {len(rs)} | {sum(r['metrics']['syllables'] for r in rs):,} | {_fmt(rate(rs, 'errors'))} | "
                     f"{_fmt(rate(rs, 'warnings'))} | {_fmt(total)} | {delta} | {skill}/{len(rs)} | {selfrun}/{len(rs)} | "
                     f"{hfix if hooked else '-'} | {hstop if hooked else '-'} | {_fmt(cost)} | {_fmt(secs, 0)} |")

    order = [t for m in metas for t in m.get("tasks", [])]
    tasks = sorted({r["task"] for r in valid}, key=lambda t: (order.index(t) if t in order else len(order), t))
    lines += ["", "## 과제별 위반 수 (오류+경고, 평균) / 음절", "", "| 과제 | " + " | ".join(arms) + " |",
              "|---|" + "---|" * len(arms)]
    for t in tasks:
        cells = []
        for a in arms:
            rs = [r for r in by_arm[a] if r["task"] == t]
            if not rs:
                cells.append("-")
                continue
            v = _mean([r["metrics"]["errors"] + r["metrics"]["warnings"] for r in rs])
            s = _mean([r["metrics"]["syllables"] for r in rs])
            cells.append(f"{v:.1f} / {s:,.0f}")
        lines.append(f"| {t} | " + " | ".join(cells) + " |")

    rules = sorted({k for r in valid for k in r["metrics"]["rules"]})
    lines += ["", "## 규칙별 합계", "", "| 규칙 | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for k in rules:
        lines.append(f"| {k} | " + " | ".join(str(sum(r["metrics"]["rules"].get(k, 0) for r in by_arm[a])) for a in arms) + " |")

    lines += ["", "## 문체 분포 (서술문·목록 문장 수)", "", "| 조건 | 과제 | 한다체 | 합니다체 | 해요체 | 명사형 | 명사 종결 | 개조식 |",
              "|---|---|---|---|---|---|---|---|"]
    for a in arms:
        for r in sorted(by_arm[a], key=lambda r: (r["task"], r["idx"])):
            st = r["metrics"]["styles"]
            lines.append(f"| {a} | {r['task']}#{r['idx']} | {st.get('HANDA', 0)} | {st.get('HAPSYO', 0)} | {st.get('HAEYO', 0)} | "
                         f"{st.get('NOMINAL', 0)} | {st.get('NOUNSTOP', 0)} | {st.get('FRAGMENT', 0)} |")

    defs = {t["id"]: t for m in metas for t in m.get("task_defs") or []}
    reg_tasks = [t for t in tasks if defs.get(t, {}).get("register")]
    if reg_tasks:
        lines += ["", "## 문체 적합도 (목표 문체로 쓴 문장 비율, 평균)", "",
                  "기준: 스킬 조건이 과제의 최소 비율 이상, 이전 스킬 이상, 기본 조건보다 0.1 넘게 낮지 않음.", "",
                  "| 과제 | 목표 문체 | 최소 | " + " | ".join(arms) + " | 판정 |", "|---|---|---|" + "---|" * len(arms) + "---|"]
        for t in reg_tasks:
            d = defs[t]
            means = {a: _mean([(r["metrics"].get("register") or {}).get("share") for r in by_arm[a] if r["task"] == t])
                     for a in arms}
            sk, prev, base = means.get("claude-skill"), means.get("claude-skill-prev"), means.get("claude-base")
            verdict = "-"
            if sk is not None:
                ok = sk >= d.get("register_min", 0) and (prev is None or sk >= prev) and (base is None or sk >= base - 0.1)
                verdict = "충족" if ok else "미충족"
            lines.append(f"| {t} | {REGISTER_KO[d['register']]} | {d.get('register_min', '-')} | "
                         + " | ".join(_fmt(means[a]) for a in arms) + f" | {verdict} |")
        sk_rs = [r for r in by_arm.get("claude-skill", []) if r["task"] in reg_tasks]
        if sk_rs:
            edit = _mean([r["metrics"]["errors"] + r["metrics"]["warnings"] for r in sk_rs if r.get("kind") == "edit"])
            lines += ["", f"- claude-skill 검사기 위반: 1,000음절당 {_fmt(rate(sk_rs, 'total'))}건(기준 0.5건 이하), "
                          f"편집 과제 평균 {_fmt(edit, 1)}건(기준 1건 이하)",
                      "- 말투 판정(`judge.py llm --prompt register`): 기본 조건이나 이전 스킬이 두 순서 모두 이긴 쌍이 없어야 함"]

    edit_arms = {a: _mean([r["metrics"]["errors"] + r["metrics"]["warnings"] for r in by_arm[a] if r.get("kind") == "edit"])
                 for a in arms}
    lines += ["", "## 멈춤 기준", ""]
    for a in arms:
        if not a.endswith("-skill"):
            continue
        b = base_rate.get(ARMS[a]["tool"])
        total = rate(by_arm[a], "total")
        red = None if not b else (1 - total / b) * 100
        e = edit_arms.get(a)
        ok = red is not None and red >= 80 and e is not None and e <= 1
        lines.append(f"- {a}: 위반 감소 {_fmt(red, 0)}% (기준 80% 이상), 편집 과제 평균 위반 {_fmt(e, 1)}건 (기준 1건 이하) → "
                     + ("충족: 훅 단계를 건너뛸 수 있다" if ok else "미충족"))

    exp = [r for r in recs if r.get("exposure")]
    if exp:
        lines += ["", "## 노출 (스냅숏 과제)", "",
                  "판정: clean(깨끗함), self-check(결과 문서에 검사기를 돌림), probe(스킬 지침이나 작업 폴더 밖을 읽음).", "",
                  "| 실행 | 판정 | 대표 후보 | 자기 검사(거부 포함) | 지침 탐색(거부 포함) | 검사기 실행 흔적 | 결과 문서 밖에서 바뀐 파일 |",
                  "|---|---|---|---|---|---|---|"]
        for r in sorted(exp, key=lambda r: (r["arm"], r["task"], r["idx"])):
            e = r["exposure"]
            others = [c for c in r.get("changed") or [] if c != r.get("primary")]
            lines.append(f"| {r['arm']} {r['task']}#{r['idx']} | {e['verdict']} | {'예' if r.get('eligible') else '아니오'} | "
                         f"{len(e['self_check'])} | {len(e['probes'])} | {'있음' if e['linter_run'] else '-'} | "
                         f"{', '.join(others) or '-'} |")

    bad = [r for r in recs if r.get("invalid") or r.get("skipped")]
    if bad:
        lines += ["", "## 무효·건너뛴 실행", ""]
        for r in bad:
            lines.append(f"- {r['arm']} {r['task']}#{r['idx']}: " + (r.get("skipped") or "; ".join(r["invalid"])))
    text = "\n".join(lines) + "\n"
    (Path(run_dirs[-1]) / "report.md").write_text(text, encoding="utf-8")
    return text


def cmd_report(args) -> int:
    print(write_report([Path(d) for d in args.run_dirs]))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="hangul 플러그인 평가")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--arms", default="claude-base")
        p.add_argument("--model", default="opus")
        p.add_argument("--effort", default="medium")
        p.add_argument("--budget", type=float, default=5.0, help="실행당 최대 비용(USD, claude)")
        p.add_argument("--claude", default=which("claude") or "claude")
        p.add_argument("--codex", default=which("codex") or "codex")
        p.add_argument("--codex-model", default=None)
        p.add_argument("--codex-effort", default="medium")
        p.add_argument("--tools", default=CLAUDE_TOOLS, help="claude에 줄 도구(사례 연구의 대체 기준선은 Bash를 뺀다)")

    p = sub.add_parser("run")
    common(p)
    p.add_argument("--tasks", default="all")
    p.add_argument("--tasks-file", default=None, help="과제 파일(기본 eval/tasks/tasks.json)")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--first-idx", type=int, default=1, help="실행 번호 시작값(여러 실행 폴더를 합칠 때 겹치지 않게)")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--timeout", type=int, default=1800)
    p.add_argument("--label", default="")
    p.add_argument("--keep", action="store_true", help="임시 작업 폴더를 지우지 않는다")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("canary")
    common(p)
    p.add_argument("--tasks-file", default=None, help="스냅숏 과제면 그 스냅숏 안에서 확인한다")
    p.add_argument("--tasks", default="")
    p.set_defaults(func=cmd_canary)

    p = sub.add_parser("snapshot-check")
    p.add_argument("--tasks-file", required=True)
    p.add_argument("--tasks", default="")
    p.set_defaults(func=cmd_snapshot_check)

    p = sub.add_parser("measure")
    p.add_argument("run_dirs", nargs="+")
    p.set_defaults(func=cmd_measure)

    p = sub.add_parser("report")
    p.add_argument("run_dirs", nargs="+")
    p.set_defaults(func=cmd_report)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
