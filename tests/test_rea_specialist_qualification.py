"""Tests for first-class specialist qualification states and staged inventory."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools import rea_specialists as specialists


def test_moose_is_a_first_class_registered_adapter() -> None:
    descriptor = specialists.adapter_status("moose")
    assert descriptor["capability_identity"] == "specialist.moose"
    assert descriptor["supported_operations"] == ["analyze-model"]
    assert descriptor["authority"] == "NONE"
    assert descriptor["production"] == "HOLD"
    assert descriptor["adapter_contract"] == specialists.ADAPTER_CONTRACT_VERSION
    names = {adapter["name"] for adapter in specialists.list_adapters()}
    assert "moose" in names
    assert len(names) == 9
    upstreams = {source["name"] for source in specialists.upstream_source_register()}
    assert "moosetechnology/Moose" in upstreams
    assert len(upstreams) == 13


def test_moose_execution_fails_closed_without_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(specialists, "_runtime_available", lambda runtime: False)
    result = specialists.execute_adapter("moose", "analyze-model", b"model")
    assert result["status"] == "UNAVAILABLE"
    assert result["error_code"] == "SPECIALIST_RUNTIME_UNAVAILABLE"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"


def test_moose_metadata_handler_holds_even_when_runtime_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(specialists, "_runtime_available", lambda runtime: True)
    monkeypatch.setattr(specialists, "_runtime_version", lambda runtime: "synthetic-1.0")
    result = specialists.execute_adapter("moose", "analyze-model", b"model")
    assert result["status"] == "FAILED"
    assert result["error_code"] == "ADAPTER_IMPLEMENTATION_HOLD"
    assert result["authority"] == "NONE"


def test_capability_states_are_complete_and_ordered() -> None:
    states = specialists.capability_states()
    assert states == [
        "DISCOVERED",
        "AVAILABLE",
        "VERSION_VERIFIED",
        "LICENSE_REVIEW_REQUIRED",
        "INPUT_QUALIFIED",
        "EXECUTED",
        "OUTPUT_VERIFIED",
        "UNAVAILABLE",
        "NOT_RUN",
        "HOLD",
    ]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"hold": True}, "HOLD"),
        ({"discovered": False}, "NOT_RUN"),
        ({"runtime_checked": False}, "DISCOVERED"),
        ({"available": False}, "UNAVAILABLE"),
        ({"available": True, "version_verified": False}, "AVAILABLE"),
        (
            {"available": True, "version_verified": True, "license_reviewed": False},
            "LICENSE_REVIEW_REQUIRED",
        ),
        (
            {
                "available": True,
                "version_verified": True,
                "license_reviewed": True,
                "input_qualified": False,
            },
            "VERSION_VERIFIED",
        ),
        (
            {
                "available": True,
                "version_verified": True,
                "license_reviewed": True,
                "input_qualified": True,
                "executed": False,
            },
            "INPUT_QUALIFIED",
        ),
        (
            {
                "available": True,
                "version_verified": True,
                "license_reviewed": True,
                "input_qualified": True,
                "executed": True,
                "output_verified": False,
            },
            "EXECUTED",
        ),
        (
            {
                "available": True,
                "version_verified": True,
                "license_reviewed": True,
                "input_qualified": True,
                "executed": True,
                "output_verified": True,
            },
            "OUTPUT_VERIFIED",
        ),
    ],
)
def test_evaluate_capability_state_is_fail_closed(
    kwargs: dict[str, bool], expected: str
) -> None:
    assert specialists.evaluate_capability_state(**kwargs) == expected


def test_staged_runtime_inventory_is_read_only_and_bounded(tmp_path: Path) -> None:
    staged = tmp_path / "wheelhouse"
    packages = staged / "packages" / "tree_sitter"
    packages.mkdir(parents=True)
    wheel_bytes = b"synthetic wheel bytes"
    wheel = staged / "tree_sitter-0.25.0-cp312-cp312-linux_x86_64.whl"
    wheel.write_bytes(wheel_bytes)
    (packages / "LICENSE").write_text("synthetic license", encoding="utf-8")
    (staged / "linked-0.1.0-py3-none-any.whl").symlink_to(wheel)

    inventory = specialists.staged_runtime_inventory([staged])
    assert inventory["inventory_only"] is True
    assert inventory["source_execution"] == "NONE"
    assert inventory["staged_re_a_runtime"] == "PRESENT"
    assert inventory["authority"] == "NONE"
    assert inventory["production"] == "HOLD"
    assert inventory["qualification"] == "HOLD"
    assert inventory["capability_states"] == specialists.capability_states()

    wheels = inventory["wheels"]
    assert isinstance(wheels, list)
    assert len(wheels) == 1
    assert wheels[0]["distribution"] == "tree_sitter"
    assert wheels[0]["version"] == "0.25.0"
    assert wheels[0]["sha256"] == hashlib.sha256(wheel_bytes).hexdigest()
    assert wheels[0]["integrity"] == "HASHED_SUPPLY_ONLY"

    package_list = inventory["packages"]
    assert isinstance(package_list, list)
    assert package_list[0]["name"] == "tree_sitter"
    assert package_list[0]["license_files"] == ["LICENSE"]
    assert package_list[0]["license_evidence"] == "FILENAME_ONLY_NOT_REVIEWED"

    commands = inventory["commands"]
    assert isinstance(commands, dict)
    assert "java" not in commands
    assert "analyzeHeadless" in commands

    absent = specialists.staged_runtime_inventory([tmp_path / "missing"])
    assert absent["staged_re_a_runtime"] == "ABSENT"
    roots = absent["roots"]
    assert isinstance(roots, list)
    assert roots[0]["present"] is False

    symlinked_root = tmp_path / "root-link"
    symlinked_root.symlink_to(staged)
    linked = specialists.staged_runtime_inventory([symlinked_root])
    assert linked["staged_re_a_runtime"] == "ABSENT"


def test_staged_runtime_inventory_rejects_invalid_path_type() -> None:
    with pytest.raises(specialists.SpecialistAdapterError, match="INVALID_INVENTORY_PATH"):
        specialists.staged_runtime_inventory([123])  # type: ignore[list-item]
