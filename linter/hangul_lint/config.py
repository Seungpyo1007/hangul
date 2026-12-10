"""프로젝트 설정 `.hangul.toml`을 찾고 읽는다."""

from __future__ import annotations

import fnmatch
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

CONFIG_NAME = ".hangul.toml"
STYLES = ("handa", "hapnida", "haeyo", "gaejosik")  # 한다체, 합니다체, 해요체, 개조식


@dataclass
class Config:
    path: Path | None = None  # 설정 파일 경로(없으면 기본값)
    style_default: str = "handa"  # handa(한다체) | hapnida(합니다체) | haeyo(해요체) | gaejosik(개조식)
    style_enforce: bool = False  # True면 문서의 다수 문체와 상관없이 기본 문체를 강제
    # 기준 문체를 정한 곳: config(설정) | existing(편집 전 문서, 훅이 정함) | path(경로별 설정) | option(--style)
    style_source: str = "config"
    style_paths: tuple[tuple[str, str], ...] = ()  # (설정 파일 기준 glob, 문체). 여러 개가 맞으면 뒤에 적은 것
    modality_form: str = "haeya"  # haeya('해야 한다') | hayeoya('하여야 한다')
    contested: str = "error"  # 개발자에게 낯선 표준 표기(콘텍스트·타깃 등): error | warn | off
    allow: frozenset[str] = field(default_factory=frozenset)  # 예외로 허용하는 표기
    disable: frozenset[str] = field(default_factory=frozenset)  # 끌 규칙 ID
    glossary_path: Path | None = None  # 프로젝트 용어집
    exclude: tuple[str, ...] = ()  # 검사하지 않을 경로(설정 파일 기준 glob)

    @property
    def root(self) -> Path | None:
        return self.path.parent if self.path else None

    def rule_enabled(self, rule_id: str) -> bool:
        return not any(rule_id == d or rule_id.startswith(d + ".") for d in self.disable)

    def _rel(self, file_path: str | os.PathLike) -> str | None:
        """설정 파일 폴더 기준 상대 경로. 그 폴더 밖이면 None."""
        if self.root is None:
            return None
        try:
            return Path(file_path).resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return None

    def excluded(self, file_path: str | os.PathLike) -> bool:
        if not self.exclude:
            return False
        rel = self._rel(file_path)
        return rel is not None and any(fnmatch.fnmatch(rel, pat) for pat in self.exclude)

    def style_for(self, file_path: str | os.PathLike) -> str | None:
        """[style.paths]에서 이 파일에 정한 문체."""
        rel = self._rel(file_path) if self.style_paths else None
        if rel is None:
            return None
        found = None
        for pat, style in self.style_paths:
            if fnmatch.fnmatch(rel, pat):
                found = style
        return found

    def for_file(self, file_path: str | os.PathLike) -> Config:
        """경로별 문체가 있으면 그 문체를 강제하는 설정을 돌려준다."""
        style = self.style_for(file_path)
        if style is None:
            return self
        return replace(self, style_default=style, style_enforce=True, style_source="path")


def find_config(start: str | os.PathLike) -> Path | None:
    p = Path(start).resolve()
    if p.is_file():
        p = p.parent
    for d in (p, *p.parents):
        c = d / CONFIG_NAME
        if c.is_file():
            return c
    return None


def load_config(path: str | os.PathLike | None) -> Config:
    if path is None:
        return Config()
    path = Path(path)
    with open(path, "rb") as f:
        data = tomllib.load(f)
    style = data.get("style", {})
    modality = data.get("modality", {})
    ortho = data.get("orthography", {})
    rules = data.get("rules", {})
    gloss = data.get("glossary", {})
    paths = data.get("paths", {})
    style_paths = style.get("paths", {})
    cfg = Config(
        path=path,
        style_default=_choice(style.get("default", "handa"), STYLES, "handa"),
        style_enforce=bool(style.get("enforce", False)),
        style_paths=tuple(
            (pat, val) for pat, val in style_paths.items() if isinstance(val, str) and val in STYLES
        ) if isinstance(style_paths, dict) else (),
        modality_form=_choice(modality.get("form", "haeya"), ("haeya", "hayeoya"), "haeya"),
        contested=_choice(ortho.get("contested", "error"), ("error", "warn", "off"), "error"),
        allow=frozenset(ortho.get("allow", [])),
        disable=frozenset(rules.get("disable", [])),
        exclude=tuple(paths.get("exclude", [])),
    )
    gp = gloss.get("path", ".hangul/glossary.tsv")
    gpath = (path.parent / gp) if gp else None
    if gpath is not None and gpath.is_file():
        cfg.glossary_path = gpath
    return cfg


def _choice(value: object, options: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in options else default
