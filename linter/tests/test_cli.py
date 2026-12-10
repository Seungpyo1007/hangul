import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-m", "hangul_lint", *args],
        cwd=ROOT, input=stdin, capture_output=True, text=True, env={"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
    )


def test_exit_codes_and_json(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("메세지를 보낸다.\n", encoding="utf-8")
    good = tmp_path / "good.md"
    good.write_text("메시지를 보낸다.\n", encoding="utf-8")
    assert run(str(good)).returncode == 0
    r = run("--json", str(bad))
    assert r.returncode == 1
    data = json.loads(r.stdout)
    assert data["summary"]["errors"] == 1
    assert data["files"][0]["findings"][0]["context_new"] == "메시지를"


def test_fix_writes_file(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("메세지를 보낸다.\n", encoding="utf-8")
    r = run("--fix", str(p))
    assert r.returncode == 0
    assert p.read_text(encoding="utf-8") == "메시지를 보낸다.\n"


def test_stdin_and_usage():
    r = run("--stdin", "--json", stdin="JSON를 받는다.\n")
    assert json.loads(r.stdout)["summary"]["errors"] == 1
    assert run().returncode == 2
