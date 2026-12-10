"""Claude Code 훅: 저장 직후 검사하고 고친다. 경고는 응답이 끝날 때 모아서 보여 준다.

실행: bin/hangul-hook <post-tool-use | stop | session-start | session-end>
입력은 표준 입력의 훅 JSON, 출력은 표준 출력의 훅 JSON이다. 무슨 일이 있어도 종료 코드 0으로 끝낸다.

- 상위 폴더에 .hangul.toml이 있으면 모든 규칙을 적용한다.
  - 자동으로 고칠 수 있는 오류: 훅이 직접 고치고 고친 줄을 모델에게 알린다(파일을 다시 읽게 한다).
  - 고칠 방법이 여럿인 오류: decision=block으로 모델에게 고치게 한다. 같은 지문이 3번째면 경고로 낮춘다.
  - 경고: 세션 상태에 쌓았다가 Stop에서 한 번만 보여 준다.
- 설정 파일이 없으면 표기·조사(R1·R2) 오류를 알리기만 한다. 고치지도 막지도 않는다(개인 노트 보호).
- 이번 편집으로 바뀐 줄의 결과만 다룬다. 기존 위반 때문에 편집이 막히지 않게 하기 위해서다.
- 기존 문서를 고칠 때는 원래 있던 문장의 문체(한다체·합니다체·해요체)를 기준으로 삼는다.
  그런 문체가 뚜렷하지 않으면 경로별 문체([style.paths]), 그다음 기본 문체를 쓴다.
- HANGUL_LINT=off면 아무것도 하지 않는다.

환경 변수
  CLAUDE_PLUGIN_DATA  세션 상태를 둘 곳(없으면 ~/.cache/hangul-lint)
  HANGUL_HOOK_LOG     훅 동작 기록(JSON Lines)을 덧붙일 파일(평가용)
  HANGUL_HOOK_DUMP    받은 훅 입력을 그대로 저장할 폴더(입력 형식 확인용)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import traceback
from collections import Counter
from dataclasses import replace
from pathlib import Path

from .config import Config, find_config, load_config
from .document import Document, Finding
from .segment import SEYO, tail
from .engine import lint_text
from .fix import apply_fixes
from .hangul import has_hangul

try:
    import fcntl
except ImportError:  # Windows: 잠금 없이 동작
    fcntl = None

MD_SUFFIX = (".md", ".markdown")
EDIT_TOOLS = {"Write", "Edit", "MultiEdit"}
PROSE = {"para", "quote", "list"}
MAX_LINES = 10
REPEAT_LIMIT = 3
SKIP_DIRS = {"node_modules", "__pycache__", "dist", "build", "venv", "target", "vendor"}
SCAN_MAX_FILES = 50
SCAN_MAX_ENTRIES = 5000
SCAN_SECONDS = 1.0
SESSION_TTL = 7 * 24 * 3600


# ── 저장소 ─────────────────────────────────────────────────────────


def data_dir() -> Path:
    d = os.environ.get("CLAUDE_PLUGIN_DATA")
    if d:
        return Path(d)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "hangul-lint"


def session_dir(inp: dict) -> Path:
    sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(inp.get("session_id") or "nosession"))[:100]
    return data_dir() / "sessions" / sid


class State:
    """세션 상태(JSON). 잠금을 걸고 읽은 뒤, 임시 파일로 바꿔 쓴다."""

    def __init__(self, sdir: Path):
        self.dir = sdir
        self.data: dict = {}

    def __enter__(self) -> "State":
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = open(self.dir / "lock", "w")
        if fcntl:
            fcntl.flock(self._lock, fcntl.LOCK_EX)
        try:
            self.data = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}
        for k, v in (("started", time.time()), ("counts", {}), ("pending", []), ("shown", []), ("touched", {}),
                     ("style", {})):
            self.data.setdefault(k, v)
        return self

    def __exit__(self, *exc) -> None:
        try:
            tmp = self.dir / "state.json.tmp"
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.dir / "state.json")
        finally:
            if fcntl:
                fcntl.flock(self._lock, fcntl.LOCK_UN)
            self._lock.close()

    def bump(self, fp: str) -> int:
        self.data["counts"][fp] = self.data["counts"].get(fp, 0) + 1
        return self.data["counts"][fp]

    def add_pending(self, item: dict) -> None:
        if item["fp"] in self.data["shown"]:
            return
        self.data["pending"] = [x for x in self.data["pending"] if x["fp"] != item["fp"]] + [item]

    def touch(self, path: Path) -> None:
        try:
            self.data["touched"][str(path)] = path.stat().st_mtime
        except OSError:
            pass


def log_event(inp: dict, event: dict) -> None:
    event = {"t": round(time.time(), 3), "session": inp.get("session_id"), **event}
    line = json.dumps(event, ensure_ascii=False) + "\n"
    targets = [session_dir(inp) / "events.jsonl"]
    if os.environ.get("HANGUL_HOOK_LOG"):
        targets.append(Path(os.environ["HANGUL_HOOK_LOG"]))
    for t in targets:
        try:
            t.parent.mkdir(parents=True, exist_ok=True)
            with open(t, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


# ── 파일 읽고 쓰기 ─────────────────────────────────────────────────


def read_doc(p: Path) -> tuple[str, bool] | None:
    """(LF로 맞춘 내용, 원래 CRLF였는지)."""
    try:
        text = p.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    crlf = "\r\n" in text
    return (text.replace("\r\n", "\n") if crlf else text), crlf


def write_doc(p: Path, text: str, crlf: bool) -> None:
    data = (text.replace("\n", "\r\n") if crlf else text).encode("utf-8")
    tmp = p.with_name(p.name + ".hangul-tmp")
    tmp.write_bytes(data)
    try:
        shutil.copymode(p, tmp)
    except OSError:
        pass
    os.replace(tmp, p)


def short(p: Path, cwd: str | None) -> str:
    try:
        return str(p.relative_to(Path(cwd).resolve())) if cwd else str(p)
    except ValueError:
        return str(p)


# ── 바뀐 줄 ────────────────────────────────────────────────────────


def changed_lines(tool: str, ti: dict, resp, text: str) -> set[int] | None:
    """이번 편집으로 생기거나 바뀐 줄 번호(1부터). None이면 파일 전체."""
    resp = resp if isinstance(resp, dict) else {}
    if tool == "Write" and resp.get("type") == "create":
        return None
    patch = resp.get("structuredPatch")
    if isinstance(patch, list) and not patch and tool == "Write" and resp.get("type") == "update":
        return set()  # 같은 내용으로 덮어썼다
    if isinstance(patch, list) and patch:
        lines: set[int] = set()
        for h in patch:
            n = int(h.get("newStart", 1) or 1)
            for ln in h.get("lines", []):
                if ln.startswith("+"):
                    lines.add(n)
                    n += 1
                elif not ln.startswith("-") and not ln.startswith("\\"):
                    n += 1
        return lines
    news: list[str] = []
    if tool == "Edit":
        news = [ti.get("new_string") or ""]
    elif tool == "MultiEdit":
        news = [e.get("new_string") or "" for e in ti.get("edits") or [] if isinstance(e, dict)]
    if not news:
        return None
    lines = set()
    for s in news:
        if not s.strip():
            continue
        i = text.find(s)
        while i >= 0:
            a = text.count("\n", 0, i) + 1
            lines.update(range(a, a + s.count("\n") + 1))
            i = text.find(s, i + max(1, len(s)))
    return lines


def in_changed(f: Finding, changed: set[int] | None) -> bool:
    return changed is None or f.line in changed


CLASS_STYLE = {"HANDA": "handa", "HAPSYO": "hapnida", "HAEYO": "haeyo"}


def original_style(text: str, changed: set[int] | None) -> str | None:
    """편집 전부터 있던 줄의 문체가 한쪽으로 뚜렷하면 그 문체(HANDA|HAPSYO|HAEYO)."""
    if changed is None:
        return None
    doc = Document.from_text(text)
    c: Counter[str] = Counter()
    for i, s in enumerate(doc.sentences):
        if doc.line_col(s.start)[0] in changed or doc.units[s.unit].kind not in PROSE:
            continue
        cls = doc.sentence_class(i)
        if cls not in CLASS_STYLE:
            continue
        if cls == "HAPSYO" and SEYO.search(tail(doc.sentence_text(i))[0]):
            continue  # '~하세요'만으로는 합니다체인지 해요체인지 알 수 없다
        c[cls] += 1
    total = sum(c.values())
    if total < 3:
        return None
    top, n = c.most_common(1)[0]
    return top if n / total >= 0.8 else None


def with_style(cfg: Config, style: str | None) -> Config:
    if not style or style not in CLASS_STYLE or cfg.style_default == "gaejosik":
        return cfg
    return replace(cfg, style_default=CLASS_STYLE[style], style_enforce=True, style_source="existing")


# ── 결과 다루기 ────────────────────────────────────────────────────


def fingerprint(path: Path, f: Finding, doc: Document) -> str:
    try:
        sent = doc.sentence_text(doc.sentence_at(f.start), masked=False)
    except Exception:  # 문장 밖(제목·표)
        sent = doc.line_text(f.line)
    raw = f"{path}|{f.rule}|{f.old}|{sent.strip()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def item_of(path: Path, f: Finding, fp: str) -> dict:
    return {"fp": fp, "path": str(path), "line": f.line, "rule": f.rule, "level": f.level,
            "old": f.context or f.old, "new": f.context_new, "message": f.message}


def fmt_item(x: dict, cwd: str | None, with_path: bool = True) -> str:
    where = (short(Path(x["path"]), cwd) + " ") if with_path else ""
    arrow = f" → '{x['new']}'" if x.get("new") is not None and x.get("new") != x.get("old") else ""
    return f"- {where}L{x['line']} {x['rule']} '{x['old']}'{arrow}: {x['message']}"


def cap(lines: list[str], n: int = MAX_LINES) -> list[str]:
    return lines[:n] + ([f"- (외 {len(lines) - n}건)"] if len(lines) > n else [])


# ── 이벤트 ─────────────────────────────────────────────────────────


def post_tool_use(inp: dict) -> dict | None:
    tool = inp.get("tool_name")
    ti = inp.get("tool_input") or {}
    if tool not in EDIT_TOOLS or not isinstance(ti, dict):
        return None
    fpath = ti.get("file_path") or ""
    if not fpath.lower().endswith(MD_SUFFIX):
        return None
    cwd = inp.get("cwd")
    p = Path(fpath)
    if not p.is_absolute():
        p = Path(cwd or ".") / p
    p = p.resolve()
    got = read_doc(p)
    if not got or not has_hangul(got[0]):
        return None
    text, crlf = got
    cp = find_config(p.parent)
    cfg = load_config(cp) if cp else Config()
    if cp and cfg.excluded(p):
        return None
    cfg = cfg.for_file(p)
    changed = changed_lines(tool, ti, inp.get("tool_response"), text)
    name = short(p, cwd)

    if cp is None:  # 간이 검사: 알리기만 한다
        res = lint_text(text, str(p), cfg, "light")
        hits = [f for f in res.findings if in_changed(f, changed)]
        log_event(inp, {"event": "post", "mode": "light", "path": str(p), "tool": tool, "notified": len(hits)})
        if not hits:
            return None
        lines = [fmt_item(item_of(p, f, ""), cwd, with_path=False) for f in hits]
        msg = [f"hangul-lint(간이 검사): {name}에서 표준 표기·조사와 다른 곳 {len(hits)}건. 의도한 표기가 아니면 고친다."]
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\n".join(msg + cap(lines))}}

    with State(session_dir(inp)) as st:
        style = None if cfg.style_default == "gaejosik" else original_style(text, changed)
        if style:
            st.data["style"][str(p)] = style
        else:
            style = st.data["style"].get(str(p))
        cfg = with_style(cfg, style)
        res = lint_text(text, str(p), cfg, "full")
        mine = [f for f in res.findings if in_changed(f, changed)]
        fixed: list[Finding] = []
        to_fix = [f for f in mine if f.level == "error" and f.fixable]
        if to_fix:
            new_text, fixed = apply_fixes(res.doc.src, to_fix)
            now = read_doc(p)
            if fixed and now and now[0] == text:
                write_doc(p, new_text, crlf)
                text = new_text
                res = lint_text(text, str(p), cfg, "full")
                mine = [f for f in res.findings if in_changed(f, changed)]
            else:
                fixed = []
        st.touch(p)
        block: list[Finding] = []
        pend = 0
        for f in mine:
            fp = fingerprint(p, f, res.doc)
            if f.level == "error" and f.new is None and st.bump(fp) < REPEAT_LIMIT:
                block.append(f)
                continue
            st.add_pending(item_of(p, f, fp))
            pend += 1

    log_event(inp, {"event": "post", "mode": "full", "path": str(p), "tool": tool, "fixed": len(fixed),
                    "blocked": len(block), "pending": pend, "style": style,
                    "changed_lines": None if changed is None else len(changed),
                    "fixes": [[f.old, f.new] for f in fixed]})
    out: dict = {}
    if fixed:
        lines = [f"- L{f.line} '{f.context or f.old}' → '{f.context_new or f.new}' ({f.rule})" for f in fixed]
        ctx = [f"hangul-lint가 {name}에서 답이 하나인 오류 {len(fixed)}건을 고쳐 저장했다. "
               "파일 내용이 바뀌었으니 이 파일을 다시 편집하기 전에 다시 읽는다."] + cap(lines)
        out["hookSpecificOutput"] = {"hookEventName": "PostToolUse", "additionalContext": "\n".join(ctx)}
        out["systemMessage"] = f"hangul-lint: {name} {len(fixed)}건 자동 수정"
    if block:
        lines = [fmt_item(item_of(p, f, ""), cwd, with_path=False) for f in block]
        out["decision"] = "block"
        out["reason"] = "\n".join(
            [f"hangul-lint: {name}에 고칠 답이 여럿인 오류 {len(block)}건이 있다. 문맥에 맞게 고친다."] + cap(lines))
    return out or None


def _walk_md(root: Path, since: float):
    t0 = time.time()
    seen = 0
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
        for fn in files:
            seen += 1
            if seen > SCAN_MAX_ENTRIES or time.time() - t0 > SCAN_SECONDS:
                return
            if not fn.lower().endswith(MD_SUFFIX):
                continue
            p = Path(d) / fn
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if m > since:
                yield p, m


def stop(inp: dict) -> dict | None:
    cwd = inp.get("cwd") or os.getcwd()
    with State(session_dir(inp)) as st:
        if inp.get("stop_hook_active"):
            st.data["last_stop"] = time.time()
            return None
        since = st.data.get("last_stop") or st.data["started"]
        root = Path(cwd).resolve()
        scanned: list[dict] = []
        if find_config(root):
            n = 0
            for p, mtime in _walk_md(root, since):
                if mtime <= st.data["touched"].get(str(p.resolve()), 0) + 0.5:
                    continue  # 훅이 이미 본 파일
                got = read_doc(p)
                if not got or not has_hangul(got[0]):
                    continue
                cp = find_config(p.parent)
                cfg = load_config(cp) if cp else Config()
                if cfg.excluded(p):
                    continue
                cfg = cfg.for_file(p)
                res = lint_text(got[0], str(p), cfg, "full")
                for f in res.errors:
                    scanned.append(item_of(p.resolve(), f, fingerprint(p.resolve(), f, res.doc)))
                n += 1
                if n >= SCAN_MAX_FILES:
                    break
        # 쌓인 경고가 아직 유효한지 파일별로 다시 확인한다
        pending = [x for x in st.data["pending"] if x["fp"] not in st.data["shown"]]
        alive: list[dict] = []
        notes: list[str] = []
        for path in dict.fromkeys(x["path"] for x in pending):
            p = Path(path)
            got = read_doc(p)
            if not got:
                continue
            cp = find_config(p.parent)
            cfg = with_style((load_config(cp) if cp else Config()).for_file(p), st.data["style"].get(path))
            res = lint_text(got[0], path, cfg, "full")
            now = {fingerprint(p, f, res.doc): f for f in res.findings}
            for x in pending:
                if x["path"] == path and x["fp"] in now:
                    f = now[x["fp"]]
                    alive.append({**x, "line": f.line, "old": f.context or f.old, "new": f.context_new})
            if any(x["path"] == path and x["rule"].startswith(("R3.", "R5.")) for x in alive):
                notes += [f"- {short(p, cwd)}: {n.message}" for n in res.notes]
        items = scanned + alive
        st.data["shown"] = list(dict.fromkeys(st.data["shown"] + [x["fp"] for x in items]))[-2000:]
        st.data["pending"] = []
        st.data["last_stop"] = time.time()

    log_event(inp, {"event": "stop", "scanned": len(scanned), "warnings": len(alive), "dropped": len(pending) - len(alive)})
    if not items:
        return None
    lines = cap([fmt_item(x, cwd) for x in items])
    head = (f"hangul-lint: 이번 턴에 쓴 한국어 문서에서 확인할 곳 {len(items)}건. "
            "고칠 곳만 고치고, 의도한 표현이면 고치지 말고 그대로 마친다.")
    body = [head] + lines + ((["요약:"] + notes[:3]) if notes else [])
    return {"decision": "block", "reason": "\n".join(body)}


def session_start(inp: dict) -> None:
    with State(session_dir(inp)):
        pass
    # 오래된 세션 상태 정리(SessionEnd가 불리지 않은 경우)
    base = data_dir() / "sessions"
    now = time.time()
    for d in base.iterdir() if base.is_dir() else []:
        try:
            if d.is_dir() and now - d.stat().st_mtime > SESSION_TTL:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def session_end(inp: dict) -> None:
    shutil.rmtree(session_dir(inp), ignore_errors=True)


EVENTS = {"post-tool-use": post_tool_use, "stop": stop, "session-start": session_start, "session-end": session_end}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        raw = sys.stdin.read()
    except Exception:
        raw = ""
    if os.environ.get("HANGUL_LINT", "").lower() == "off" or not argv or argv[0] not in EVENTS:
        return 0
    try:
        inp = json.loads(raw) if raw.strip() else {}
        dump = os.environ.get("HANGUL_HOOK_DUMP")
        if dump:
            Path(dump).mkdir(parents=True, exist_ok=True)
            (Path(dump) / f"{time.time():.6f}-{argv[0]}.json").write_text(raw, encoding="utf-8")
        out = EVENTS[argv[0]](inp)
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception:
        try:
            d = data_dir()
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "errors.log", "a", encoding="utf-8") as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {argv[0]}\n{traceback.format_exc()}\n")
        except OSError:
            pass
    return 0
