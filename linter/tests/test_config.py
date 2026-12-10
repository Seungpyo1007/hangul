from hangul_lint.config import Config, load_config


def write(tmp_path, text):
    p = tmp_path / ".hangul.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_style_values_and_fallback(tmp_path):
    assert load_config(write(tmp_path, '[style]\ndefault = "haeyo"\n')).style_default == "haeyo"
    assert load_config(write(tmp_path, '[style]\ndefault = "gaejosik"\n')).style_default == "gaejosik"
    assert load_config(write(tmp_path, '[style]\ndefault = "banmal"\n')).style_default == "handa"


def test_style_paths_last_match_wins(tmp_path):
    cfg = load_config(write(tmp_path, '[style.paths]\n"*.md" = "hapnida"\n"docs/spec/*" = "handa"\n"notes/*" = "banmal"\n'))
    assert cfg.style_paths == (("*.md", "hapnida"), ("docs/spec/*", "handa"))  # 잘못된 값은 건너뛴다
    assert cfg.style_for(tmp_path / "README.md") == "hapnida"
    assert cfg.style_for(tmp_path / "docs" / "spec" / "a.md") == "handa"
    assert cfg.style_for(tmp_path / "notes" / "a.md") == "hapnida"
    one = cfg.for_file(tmp_path / "README.md")
    assert (one.style_default, one.style_enforce, one.style_source) == ("hapnida", True, "path")
    assert cfg.for_file(tmp_path / "a.txt") is cfg
    assert cfg.for_file(tmp_path.parent / "elsewhere.md") is cfg  # 설정 폴더 밖


def test_exclude_unchanged_and_no_config(tmp_path):
    cfg = load_config(write(tmp_path, '[paths]\nexclude = ["drafts/*"]\n'))
    assert cfg.excluded(tmp_path / "drafts" / "a.md")
    assert not cfg.excluded(tmp_path / "docs" / "a.md")
    assert Config().for_file(tmp_path / "a.md").style_source == "config"
