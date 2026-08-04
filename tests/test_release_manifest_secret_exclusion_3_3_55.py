from __future__ import annotations

from pathlib import Path

from scripts import generate_release_manifest


def test_release_manifest_excludes_local_secrets_but_keeps_example(
    tmp_path: Path,
    monkeypatch,
) -> None:
    (tmp_path / "safe.txt").write_text("safe\n", encoding="utf-8")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("TOKEN=secret\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("OPENAI_API_KEY=\n", encoding="utf-8")

    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / ".env").write_text("TOKEN=nested-secret\n", encoding="utf-8")

    streamlit = tmp_path / ".streamlit"
    streamlit.mkdir()
    (streamlit / "secrets.toml").write_text(
        'api_key = "secret"\n',
        encoding="utf-8",
    )

    monkeypatch.setattr(generate_release_manifest, "ROOT", tmp_path)
    paths = {item["path"] for item in generate_release_manifest.entries()}

    assert "safe.txt" in paths
    assert ".env.example" in paths
    assert ".env" not in paths
    assert ".env.local" not in paths
    assert "nested/.env" not in paths
    assert ".streamlit/secrets.toml" not in paths
