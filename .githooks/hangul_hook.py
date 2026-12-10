"""git 훅: 커밋할 마크다운 문서와 커밋 메시지를 hangul-lint로 검사한다.

    python3 .githooks/hangul_hook.py pre-commit
    python3 .githooks/hangul_hook.py commit-msg <메시지 파일>

pre-commit은 스테이징한 .md 문서를 검사해서 오류가 있으면 커밋을 막는다. 통과한 문서 끝에는
렌더링하면 보이지 않는 검사 표시(HTML 주석)를 넣거나 버전을 갱신한다. 검사 대상과 제외 경로는
저장소 루트의 .hangul.toml을 따른다.

commit-msg는 제목이 Conventional Commits 형식인지 보고 설명과 본문을 검사기로 돌린다.
형식이 틀렸거나 검사기 오류가 있으면 커밋을 막는다. 경고는 보여 주기만 한다.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "linter"))

from hangul_lint import __version__  # noqa: E402
from hangul_lint.cli import format_finding  # noqa: E402
from hangul_lint.config import find_config, load_config  # noqa: E402
from hangul_lint.engine import lint_text  # noqa: E402

TYPES = ("feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert")
HEADER = re.compile(r"(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9][a-z0-9-]*)\))?!?: (?P<desc>\S.*)")
HEADER_MAX = 72
GIT_MADE = re.compile(r'Merge |Revert "|fixup! |squash! |amend! ')  # git이 만든 제목은 검사하지 않는다
SCISSORS = "------------------------ >8 ------------------------"
STAMP = f"<!-- hangul-lint {__version__} 검사 통과 -->"
STAMP_LINE = re.compile(r"<!-- hangul-lint \S+ 검사 통과 -->")
NO_STAMP = ("skills/",)  # 모델이 읽거나 본뜨는 파일(스킬 지침, 템플릿)에는 표시를 넣지 않는다
MD_SUFFIX = (".md", ".markdown")


def git(*args: str, data: str | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, input=data, capture_output=True, encoding="utf-8", check=True)
    return r.stdout


def with_stamp(text: str) -> str:
    """검사 표시를 문서 끝에 하나만 둔다. 표시 아래에 글을 덧붙여 중간에 남은 옛 표시는 지운다.
    코드 블록 안에 예시로 적은 표시는 건드리지 않는다."""
    lines: list[str] = []
    fence = ""
    drop_blank = False
    for line in text.rstrip("\n").split("\n"):
        if drop_blank:
            drop_blank = False
            if not line.strip():
                continue
        mark = line.lstrip()[:3]
        if mark in ("```", "~~~") and (not fence or mark == fence):
            fence = "" if fence else mark
        elif not fence and STAMP_LINE.fullmatch(line.strip()):
            # 옛 표시 자리는 빈 줄 하나로 바꾼다. 위아래 문단이 한 문단으로 붙지 않게 하려는 것이다.
            if lines and lines[-1].strip():
                lines.append("")
            drop_blank = True
            continue
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    body = "\n".join(lines)
    return (body + "\n\n" if body else "") + STAMP + "\n"


def write_index(path: str, text: str) -> None:
    """스테이징한 내용만 바꾼다. 작업 폴더에서 스테이징하지 않은 수정은 건드리지 않는다."""
    mode = git("ls-files", "--stage", "--", path).split()[0]
    sha = git("hash-object", "-w", "--stdin", f"--path={path}", data=text).strip()
    git("update-index", "--cacheinfo", f"{mode},{sha},{path}")


def pre_commit() -> int:
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0")
    # 'git commit <경로>'로 일부만 커밋할 때는 임시 색인을 쓴다. 그 색인을 고치면 원래 색인과 어긋나므로 표시를 넣지 않는다.
    partial = "next-index" in os.environ.get("GIT_INDEX_FILE", "")
    errors = 0
    stamped: list[str] = []
    unstamped: list[str] = []
    for path in (n for n in names if n.endswith(MD_SUFFIX)):
        cfg = load_config(find_config(ROOT / path))
        if cfg.excluded(ROOT / path):
            continue
        cfg = cfg.for_file(ROOT / path)
        try:
            text = git("show", f":{path}")
        except UnicodeDecodeError:
            print(f"{path}: UTF-8 문서가 아니라 검사하지 못했다", file=sys.stderr)
            errors += 1
            continue
        res = lint_text(text, path, cfg, "full")
        if res.findings:
            print(path)
            for f in res.findings:
                print(format_finding(f))
        errors += len(res.errors)
        if res.errors or path.startswith(NO_STAMP):
            continue
        new = with_stamp(text)
        if new == text:
            continue
        if partial:
            unstamped.append(path)
            continue
        write_index(path, new)
        work = ROOT / path
        if work.is_file():
            cur = work.read_text(encoding="utf-8")
            if with_stamp(cur) != cur:
                work.write_text(with_stamp(cur), encoding="utf-8")
        stamped.append(path)
    if errors:
        print(f"hangul-lint: 오류 {errors}건이 있어 커밋을 막았다. 자동으로 고칠 수 있는 오류는 "
              "'python3 skills/spec-writing/scripts/check.py --fix <파일>'로 고친 뒤 다시 스테이징한다.", file=sys.stderr)
        return 1
    if stamped:
        print("hangul-lint: 검사 표시를 넣었다: " + ", ".join(stamped))
    if unstamped:
        print("hangul-lint: 경로를 지정한 커밋이라 검사 표시를 넣지 않았다. 다음 커밋에서 넣는다: " + ", ".join(unstamped))
    return 0


def comment_char() -> str:
    try:
        c = git("config", "core.commentChar").strip()
    except subprocess.CalledProcessError:
        return "#"
    return c if c and c != "auto" else "#"


def strip_message(raw: str, comment: str = "#") -> str:
    """git이 커밋 전에 지우는 주석 줄과 가위 표시 아래(git commit -v의 diff)를 뗀다."""
    out = []
    for line in raw.split("\n"):
        if line.startswith(comment):
            if SCISSORS in line:
                break
            continue
        out.append(line.rstrip())
    return "\n".join(out).strip("\n")


def check_header(header: str) -> list[str]:
    problems = []
    m = HEADER.fullmatch(header)
    if not m or m["type"] not in TYPES:
        problems.append("제목은 '유형(범위): 설명' 형식으로 쓴다. 유형: " + ", ".join(TYPES))
    if len(header) > HEADER_MAX:
        problems.append(f"제목이 {len(header)}자다. {HEADER_MAX}자 이하로 줄인다")
    if header.endswith("."):
        problems.append("제목 끝에 마침표를 찍지 않는다")
    return problems


def commit_msg(msg_file: str) -> int:
    lines = strip_message(Path(msg_file).read_text(encoding="utf-8"), comment_char()).split("\n")
    header = lines[0].strip()
    if not header or GIT_MADE.match(header):
        return 0
    problems = check_header(header)
    if len(lines) > 1 and lines[1].strip():
        problems.append("제목과 본문 사이는 한 줄 비운다")
    m = HEADER.fullmatch(header)
    # 설명은 문서 제목처럼 명사로 끝맺으므로 마크다운 제목으로 검사한다. 줄 번호는 메시지와 같게 둔다.
    doc = "# " + (m["desc"] if m else header) + "\n" + "\n".join(lines[1:]) + "\n"
    res = lint_text(doc, "커밋 메시지", load_config(find_config(ROOT)), "full")
    if problems or res.findings:
        print("커밋 메시지")
        for p in problems:
            print(f"  L1  형식  {p}")
        for f in res.findings:
            print(format_finding(f))
    if problems or res.errors:
        print("hangul-lint: 커밋 메시지를 고친 뒤 다시 커밋한다.", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["pre-commit"]:
        return pre_commit()
    if argv[:1] == ["commit-msg"] and len(argv) == 2:
        return commit_msg(argv[1])
    print("사용: hangul_hook.py pre-commit | commit-msg <메시지 파일>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
