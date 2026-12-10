"""명령줄 도구: hangul-lint [경로 ...] [--json] [--fix]

종료 코드: 0 = 오류 없음, 1 = 오류 남음, 2 = 사용법 오류.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .config import STYLES, Config, find_config, load_config
from .engine import Result, fix_text, lint_text

SKIP_DIRS = {"node_modules", "__pycache__", "dist", "build", "venv"}
MD_SUFFIX = (".md", ".markdown")
LEVEL_KO = {"error": "오류", "warning": "경고"}


def force_utf8_console() -> None:
    """출처: humanize-korean scripts/console.py (MIT)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def iter_files(paths: list[str]):
    for p in paths:
        path = Path(p)
        if path.is_dir():
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
                for name in sorted(files):
                    if name.endswith(MD_SUFFIX):
                        yield Path(root) / name
        else:
            yield path


class ConfigCache:
    def __init__(self, explicit: str | None, disabled: bool):
        self.explicit = load_config(explicit) if explicit else None
        self.disabled = disabled
        self._by_path: dict[Path | None, Config] = {}

    def for_file(self, path: Path | None) -> tuple[Config, bool]:
        """(설정, 설정 파일을 찾았는지)."""
        if self.explicit is not None:
            return self.explicit, True
        if self.disabled or path is None:
            return Config(), False
        cp = find_config(path.parent if path.suffix else path)
        if cp not in self._by_path:
            self._by_path[cp] = load_config(cp)
        return self._by_path[cp], cp is not None


def format_finding(f) -> str:
    quote = f.context or f.old
    arrow = f" → '{f.context_new}'" if f.context_new is not None and f.context_new != quote else ""
    mark = " [자동]" if f.fixable else ""
    return f"  L{f.line}:{f.col}  {LEVEL_KO[f.level]}  {f.rule}  '{quote}'{arrow}  {f.message}{mark}"


def main(argv: list[str] | None = None) -> int:
    force_utf8_console()
    ap = argparse.ArgumentParser(prog="hangul-lint", description="한국어 기술 문서(설계 문서·명세) 검사기")
    ap.add_argument("paths", nargs="*", help="검사할 .md 파일이나 폴더")
    ap.add_argument("--json", action="store_true", help="JSON으로 출력")
    ap.add_argument("--fix", action="store_true", help="자동으로 고칠 수 있는 오류를 고쳐 저장")
    ap.add_argument("--fix-warnings", action="store_true", help="--fix와 함께 쓰면 자동으로 고칠 수 있는 경고도 고친다")
    ap.add_argument("--mode", choices=["full", "light", "auto"], default="full",
                    help="full=모든 규칙, light=표기·조사 오류만, auto=설정 파일이 있으면 full")
    ap.add_argument("--config", help="설정 파일(.hangul.toml) 경로")
    ap.add_argument("--no-config", action="store_true", help="설정 파일을 찾지 않는다")
    ap.add_argument("--stdin", action="store_true", help="표준 입력을 검사")
    ap.add_argument("--stdin-path", help="--stdin 내용의 가상 경로(설정 탐색용)")
    ap.add_argument("--rules", help="돌릴 규칙만, 예: R1,R2")
    ap.add_argument("--style", choices=STYLES,
                    help="이 문체를 기준으로 검사: handa(한다체), hapnida(합니다체), haeyo(해요체), gaejosik(개조식)")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    if not args.paths and not args.stdin:
        ap.print_usage(sys.stderr)
        return 2
    only = {r.strip().upper() for r in args.rules.split(",")} if args.rules else None
    configs = ConfigCache(args.config, args.no_config)

    jobs: list[tuple[Path | None, str]] = []
    if args.stdin:
        jobs.append((Path(args.stdin_path) if args.stdin_path else None, sys.stdin.read()))
    for p in iter_files(args.paths):
        try:
            jobs.append((p, p.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as e:
            print(f"{p}: 읽지 못함 ({e})", file=sys.stderr)

    files_out = []
    total_err = total_warn = total_fixed = 0
    for path, text in jobs:
        cfg, has_cfg = configs.for_file(path)
        if path is not None and cfg.excluded(path):
            continue
        if path is not None:
            cfg = cfg.for_file(path)
        if args.style:
            cfg = replace(cfg, style_default=args.style, style_enforce=True, style_source="option")
        mode = args.mode if args.mode != "auto" else ("full" if has_cfg else "light")
        name = str(path) if path else "<stdin>"
        applied = []
        if args.fix:
            new_text, applied, res = fix_text(text, name, cfg, mode, include_warnings=args.fix_warnings)
            if only:
                res = lint_text(new_text, name, cfg, mode, only=only)
            if applied and path is not None:
                path.write_text(new_text, encoding="utf-8")
            elif applied and path is None:
                sys.stdout.write(new_text)
        else:
            res = lint_text(text, name, cfg, mode, only=only)
        total_err += len(res.errors)
        total_warn += len(res.warnings)
        total_fixed += len(applied)
        files_out.append((name, mode, cfg, res, applied))

    if args.json:
        payload = {
            "version": __version__,
            "files": [
                {
                    "path": name,
                    "mode": mode,
                    "config": str(cfg.path) if cfg.path else None,
                    "style": {"default": cfg.style_default, "enforce": cfg.style_enforce, "source": cfg.style_source},
                    "fixed": [f.to_dict() for f in applied],
                    "findings": [f.to_dict() for f in res.findings],
                    "notes": [n.message for n in res.notes],
                }
                for name, mode, cfg, res, applied in files_out
            ],
            "summary": {"errors": total_err, "warnings": total_warn, "fixed": total_fixed},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for name, mode, cfg, res, applied in files_out:
            if not res.findings and not applied:
                continue
            print(name + ("" if mode == "full" else "  (간이 검사: 표기·조사 오류만)"))
            for f in applied:
                print(f"  L{f.line}:{f.col}  고침  {f.rule}  '{f.old}' → '{f.new}'")
            for f in res.findings:
                print(format_finding(f))
            for n in res.notes:
                print(f"  요약  {n.message}")
        fixable = sum(1 for _, _, _, r, _ in files_out for f in r.findings if f.fixable)
        tail = f", 고침 {total_fixed}건" if args.fix else (f" (자동 수정 가능 {fixable}건: --fix)" if fixable else "")
        print(f"파일 {len(files_out)}개 · 오류 {total_err}건 · 경고 {total_warn}건{tail}")
    return 1 if total_err else 0


def _print_result(res: Result) -> None:  # 디버그용
    for f in res.findings:
        print(format_finding(f))
