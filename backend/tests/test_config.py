"""Settings (app/config.py): the repo-root .env is read wherever the app is started from, API keys never
appear in logs or reprs, and tests stay on the offline mock provider whatever a developer's .env says."""

from pathlib import Path

from app.config import REPO_ROOT, Settings, settings


def test_repo_root_env_file_is_read_from_any_working_directory():
    env_files = [Path(p) for p in Settings.model_config["env_file"]]
    assert REPO_ROOT / ".env" in env_files
    assert all(p.is_absolute() for p in env_files)
    assert (REPO_ROOT / ".env.example").exists()


def test_groq_settings_load_from_an_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("GROQ_API_KEY=gsk_test_123\nLLM_TEXT_MODEL=openai/gpt-oss-120b\nLLM_VISION_MODEL=qwen/vision\n")
    s = Settings(_env_file=env)
    assert s.groq_api_key.get_secret_value() == "gsk_test_123"
    assert s.llm_text_model == "openai/gpt-oss-120b"
    assert s.llm_vision_model == "qwen/vision"


def test_api_keys_never_appear_in_repr_or_str():
    s = Settings(_env_file=None, groq_api_key="gsk_do_not_log", openai_api_key="sk-do-not-log")
    for text in (repr(s), str(s), repr(s.model_dump())):
        assert "gsk_do_not_log" not in text
        assert "sk-do-not-log" not in text


def test_tests_always_use_the_offline_mock_provider():
    # conftest.py forces LLM_PROVIDER=mock, so a developer's real key in .env never causes network calls in tests.
    assert settings.llm_provider == "mock"
