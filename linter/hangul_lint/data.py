"""data/*.tsv 읽기. 첫 줄은 열 이름, '#'으로 시작하는 줄은 주석이다."""

from __future__ import annotations

import csv
import functools
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


def read_tsv(path: str | Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with open(path, encoding="utf-8", newline="") as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    reader = csv.DictReader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        rows.append({k: (v or "").strip() for k, v in row.items() if k is not None})
    return rows


@functools.cache
def builtin(name: str) -> tuple[dict[str, str], ...]:
    return tuple(read_tsv(DATA_DIR / name))
