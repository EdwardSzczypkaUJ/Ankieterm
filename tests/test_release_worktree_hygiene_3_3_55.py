from __future__ import annotations

from core.system_integrity import _is_mutable_or_generated


def test_linked_worktree_metadata_is_not_release_content() -> None:
    assert _is_mutable_or_generated(".git") is True
    assert _is_mutable_or_generated(".git/config") is True


def test_source_manifests_are_generated_release_evidence() -> None:
    assert _is_mutable_or_generated("SOURCE_MANIFEST_3.3.54.json") is True
    assert _is_mutable_or_generated("SOURCE_MANIFEST_3.3.55.json") is True
    assert _is_mutable_or_generated("docs/SOURCE_MANIFEST_example.json") is True


def test_normal_source_files_are_not_hidden_by_the_hygiene_rule() -> None:
    assert _is_mutable_or_generated(".gitattributes") is False
    assert _is_mutable_or_generated("examples/block_platform/test_responses/sample.jsonl") is False
