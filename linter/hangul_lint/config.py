"""프로젝트 설정 `.hangul.toml`을 찾고 읽는다."""

from __future__ import annotations

import fnmatch
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = ".hangul.toml"
STYLES = ("handa", "hapnida", "haeyo", "gaejosik")  # 한다체, 합니다체, 해요체, 개조식


@dataclass
class Config:
    path: Path | None = None  # 설정 파일 경로(없으면 기본값)
    style_default: str = "handa"  # handa(한다체) | hapnida(합니다체) | haeyo(해요체) | gaejosik(개조식)
    style_enforce: bool = False  # True면 문서의 다수 문체와 상관없이 기본 문체를 강제
    style_source: str = "config"  # 기준 문체를 정한 곳: config(설정) | existing(편집 전 문서, 훅이 정함)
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

    def excluded(self, file_path: str | os.PathLike) -> bool:
        if not self.exclude or self.root is None:
            return False
        try:
            rel = Path(file_path).resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return False
        return any(fnmatch.fnmatch(rel, pat) for pat in self.exclude)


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
    cfg = Config(
        path=path,
        style_default=_choice(style.get("default", "handa"), STYLES, "handa"),
        style_enforce=bool(style.get("enforce", False)),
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
