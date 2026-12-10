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


def test_style_option_and_path_entries(tmp_path):
    doc = tmp_path / "README.md"
    doc.write_text("설치한다. 실행한다.\n", encoding="utf-8")
    plain = json.loads(run("--json", "--no-config", str(doc)).stdout)["files"][0]
    assert plain["findings"] == [] and plain["style"]["source"] == "config"
    forced = json.loads(run("--json", "--no-config", "--style", "hapnida", str(doc)).stdout)["files"][0]
    assert forced["style"] == {"default": "hapnida", "enforce": True, "source": "option"}
    assert [x["rule"] for x in forced["findings"]] == ["R4.style", "R4.style"]
    (tmp_path / ".hangul.toml").write_text('[style.paths]\n"README.md" = "hapnida"\n', encoding="utf-8")
    by_path = json.loads(run("--json", str(doc)).stdout)["files"][0]
    assert by_path["style"]["source"] == "path" and len(by_path["findings"]) == 2
    assert "경로별로 정한 문체는 합니다체" in by_path["findings"][0]["message"]
