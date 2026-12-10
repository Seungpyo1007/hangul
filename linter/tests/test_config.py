from hangul_lint.config import load_config


def write(tmp_path, text):
    p = tmp_path / ".hangul.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_style_values_and_fallback(tmp_path):
    assert load_config(write(tmp_path, '[style]\ndefault = "haeyo"\n')).style_default == "haeyo"
    assert load_config(write(tmp_path, '[style]\ndefault = "gaejosik"\n')).style_default == "gaejosik"
    assert load_config(write(tmp_path, '[style]\ndefault = "banmal"\n')).style_default == "handa"


def test_exclude_unchanged(tmp_path):
    cfg = load_config(write(tmp_path, '[paths]\nexclude = ["drafts/*"]\n'))
    assert cfg.excluded(tmp_path / "drafts" / "a.md")
    assert not cfg.excluded(tmp_path / "docs" / "a.md")
