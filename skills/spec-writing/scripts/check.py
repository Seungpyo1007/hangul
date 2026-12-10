#!/usr/bin/env python3
"""hangul-lint 실행기(스킬용).

사용: python3 <스킬 폴더>/scripts/check.py [--fix] 파일.md ...
검사기 위치: 환경 변수 HANGUL_LINT_ROOT(linter 폴더) → 이 파일의 실제 위치에서 위로 올라가며 찾은 linter/

검사기는 Python 3.11 이상이 필요하다. `python3`가 더 낮은 버전이면(macOS 기본 /usr/bin/python3는 3.9)
3.11 이상을 찾아 그 Python으로 다시 실행한다. 이 파일은 3.9에서도 읽히도록 3.10 이후 문법을 쓰지 않는다.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

NEED = (3, 11)
CANDIDATES = [f"python3.{m}" for m in range(15, 10, -1)] + ["python3"]
FALLBACKS = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3"]


def find_linter() -> Path | None:
    cands = [Path(os.environ["HANGUL_LINT_ROOT"])] if os.environ.get("HANGUL_LINT_ROOT") else []
    cands += [d / "linter" for d in Path(__file__).resolve().parents]
    for c in cands:
        if (c / "hangul_lint" / "__init__.py").is_file():
            return c
    return None


def newer_python() -> str | None:
    seen = set()
    for p in [shutil.which(c) for c in CANDIDATES] + FALLBACKS:
        if not p or p in seen or not os.access(p, os.X_OK):
            continue
        seen.add(p)
        try:
            r = subprocess.run([p, "-c", "import sys; print(sys.version_info >= %r)" % (NEED,)],
                               capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.stdout.strip() == "True":
            return p
    return None


def main() -> int:
    if sys.version_info < NEED:
        p = None if os.environ.get("HANGUL_LINT_REEXEC") else newer_python()
        if p:
            os.environ["HANGUL_LINT_REEXEC"] = "1"
            os.execv(p, [p, str(Path(__file__).resolve()), *sys.argv[1:]])
        print(f"hangul-lint: Python 3.11 이상이 필요하다(지금 {sys.version.split()[0]}). "
              "python3.11 이상을 설치하거나 그 Python으로 이 스크립트를 실행한다.", file=sys.stderr)
        return 2
    root = find_linter()
    if root is None:
        print("hangul-lint: 검사기(linter/hangul_lint)를 찾지 못했다. HANGUL_LINT_ROOT에 linter 폴더 경로를 넣는다.",
              file=sys.stderr)
        return 2
    sys.path.insert(0, str(root))
    from hangul_lint.cli import main as cli_main

    return cli_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
