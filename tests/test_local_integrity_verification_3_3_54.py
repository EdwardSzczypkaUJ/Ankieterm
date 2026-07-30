from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from core.system_integrity import (
    audit_release_integrity,
    load_local_integrity_trust,
    revoke_local_integrity_verification,
    verify_local_integrity_file,
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _minimal_install(tmp_path: Path) -> Path:
    tracked = b"release file\n"
    (tmp_path / "tracked.txt").write_bytes(tracked)
    (tmp_path / "FILE_MANIFEST_SHA256.txt").write_text(
        f"{_sha(tracked)}  tracked.txt\n",
        encoding="utf-8",
    )
    (tmp_path / "config").mkdir()
    return tmp_path


def test_env_can_be_verified_without_storing_secret_contents(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    secret = "OPENAI_API_KEY=sk-test-secret-value\n"
    (root / ".env").write_text(secret, encoding="utf-8")

    before = audit_release_integrity(root)
    assert before["status"] == "WARN"
    assert [item["path"] for item in before["untracked_items"]] == [".env"]

    entry = verify_local_integrity_file(
        root,
        ".env",
        reason="Local AI provider credentials.",
        approved_by="test-admin",
    )
    assert entry["category"] == "LOCAL_SECRET_CONFIG"

    registry_path = root / "config" / "local_integrity_trust.json"
    registry_text = registry_path.read_text(encoding="utf-8")
    assert "sk-test-secret-value" not in registry_text
    assert "OPENAI_API_KEY" not in registry_text
    registry = json.loads(registry_text)
    assert registry["entries"][".env"]["sha256"] == _sha((root / ".env").read_bytes())

    after = audit_release_integrity(root)
    assert after["status"] == "PASS"
    assert after["summary"]["verified_local"] == 1
    assert after["summary"]["untracked"] == 0
    assert after["verified_local_items"][0]["status"] == "VERIFIED_LOCAL"


def test_changed_verified_file_is_reported_as_stale_until_reverified(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    env_path = root / ".env"
    env_path.write_text("OPENAI_API_KEY=first\n", encoding="utf-8")
    verify_local_integrity_file(root, ".env", reason="Initial local provider configuration.")

    env_path.write_text("OPENAI_API_KEY=second\n", encoding="utf-8")
    changed = audit_release_integrity(root)
    assert changed["status"] == "FAIL"
    assert changed["summary"]["verification_stale"] == 1
    assert changed["stale_verification_items"][0]["path"] == ".env"

    verify_local_integrity_file(root, ".env", reason="Rotated local provider key.")
    refreshed = audit_release_integrity(root)
    assert refreshed["status"] == "PASS"
    assert refreshed["summary"]["verification_stale"] == 0


def test_modified_release_file_can_be_explicitly_verified_as_local_override(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    (root / "tracked.txt").write_text("local approved override\n", encoding="utf-8")

    modified = audit_release_integrity(root)
    assert modified["status"] == "FAIL"
    assert modified["items"][0]["status"] == "MODIFIED"

    verify_local_integrity_file(
        root,
        "tracked.txt",
        reason="Administrator-approved integration override.",
        category="APPROVED_LOCAL_OVERRIDE",
    )
    verified = audit_release_integrity(root)
    assert verified["status"] == "PASS"
    assert verified["items"][0]["status"] == "VERIFIED_LOCAL_OVERRIDE"
    assert verified["summary"]["verified_local_overrides"] == 1


def test_revoke_returns_file_to_untracked_state(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    (root / ".env").write_text("A=B\n", encoding="utf-8")
    verify_local_integrity_file(root, ".env", reason="Local environment.")
    assert revoke_local_integrity_verification(root, ".env") is True
    assert revoke_local_integrity_verification(root, ".env") is False

    result = audit_release_integrity(root)
    assert result["status"] == "WARN"
    assert result["summary"]["untracked"] == 1
    assert load_local_integrity_trust(root)["entries"] == {}


def test_local_verification_rejects_traversal_symlink_and_control_files(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    outside = tmp_path.parent / "outside-secret.txt"
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(ValueError):
        verify_local_integrity_file(root, "../outside-secret.txt", reason="no")
    with pytest.raises(ValueError):
        verify_local_integrity_file(root, "FILE_MANIFEST_SHA256.txt", reason="no")
    with pytest.raises(ValueError):
        verify_local_integrity_file(root, "config/local_integrity_trust.json", reason="no")

    link = root / "linked-secret.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are not supported in this environment")
    with pytest.raises(ValueError):
        verify_local_integrity_file(root, "linked-secret.txt", reason="no")


def test_missing_verified_optional_file_is_reported_as_orphaned_warning(tmp_path: Path) -> None:
    root = _minimal_install(tmp_path)
    env_path = root / ".env"
    env_path.write_text("A=B\n", encoding="utf-8")
    verify_local_integrity_file(root, ".env", reason="Local environment.")
    env_path.unlink()

    result = audit_release_integrity(root)
    assert result["status"] == "WARN"
    assert result["summary"]["verification_orphaned"] == 1
    assert result["orphaned_verification_items"][0]["status"] == "VERIFICATION_ORPHANED"
