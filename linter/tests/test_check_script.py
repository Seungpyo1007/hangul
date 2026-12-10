"""스킬의 check.py: 기본 python3가 3.11보다 낮아도(macOS /usr/bin/python3 = 3.9) 검사기가 돌아야 한다."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "skills" / "spec-writing" / "scripts" / "check.py"
DOC = "# 시험\n\n서버는 메세지를 보낸다.\n"


def _old_python() -> str | None:
    p = "/usr/bin/python3"
    if not Path(p).exists():
        return None
    r = subprocess.run([p, "-c", "import sys; print(sys.version_info < (3, 11))"], capture_output=True, text=True)
    return p if r.stdout.strip() == "True" else None


OLD = _old_python()


def test_runs_on_current_python(tmp_path):
    doc = tmp_path / "a.md"
    doc.write_text(DOC, encoding="utf-8")
    r = subprocess.run([sys.executable, str(CHECK), str(doc)], capture_output=True, text=True)
    assert "'메세지를' → '메시지를'" in r.stdout, r.stderr


@pytest.mark.skipif(OLD is None, reason="3.11 미만 Python이 없다")
def test_reexecs_from_old_python(tmp_path):
    doc = tmp_path / "a.md"
    doc.write_text(DOC, encoding="utf-8")
    r = subprocess.run([OLD, str(CHECK), str(doc)], capture_output=True, text=True)
    assert "'메세지를' → '메시지를'" in r.stdout, r.stderr


@pytest.mark.skipif(OLD is None, reason="3.11 미만 Python이 없다")
def test_explains_when_no_new_python(tmp_path):
    doc = tmp_path / "a.md"
    doc.write_text(DOC, encoding="utf-8")
    env = {"PATH": "/usr/bin:/bin", "HANGUL_LINT_REEXEC": "1"}
    r = subprocess.run([OLD, str(CHECK), str(doc)], capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "3.11 이상" in r.stderr and "Traceback" not in r.stderr
