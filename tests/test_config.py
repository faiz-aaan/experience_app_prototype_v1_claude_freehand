from guide import config


def test_reads_the_key_from_env_file(tmp_path, monkeypatch):
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "SPEND_LIMIT_USD"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=sk-or-mine\nSPEND_LIMIT_USD=1\n", encoding="utf-8-sig")
    settings = config.load({"OPENROUTER_API_KEY": "other"}, env)
    assert (settings.api_key, settings.spend_limit) == ("sk-or-mine", 1.0)


def test_asks_for_a_key_when_none_is_filled_in(tmp_path, monkeypatch):
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert config.load({}, config.ROOT / ".env.example").provider is None
