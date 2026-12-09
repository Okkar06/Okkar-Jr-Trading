"""Persisted state (kill switch, paper account) survives a briefly locked file
on Windows, and a save that cannot complete is never reported as done."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from trading_bot import atomic_file
from trading_bot.atomic_file import atomic_write_text
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore


def flaky_replace(monkeypatch: pytest.MonkeyPatch, failures: int) -> list[int]:
    calls: list[int] = []
    real = os.replace

    def replace(source: Any, target: Any) -> None:
        calls.append(1)
        if len(calls) <= failures:
            raise PermissionError(13, "Access is denied")
        real(source, target)

    monkeypatch.setattr(atomic_file.os, "replace", replace)
    return calls


def leftovers(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if path.suffix == ".tmp")


def test_a_briefly_locked_file_is_retried_and_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    calls = flaky_replace(monkeypatch, failures=3)
    pauses: list[float] = []
    atomic_write_text(target, "new", sleep=pauses.append)
    assert target.read_text(encoding="utf-8") == "new"
    assert len(calls) == 4 and pauses == [0.1, 0.1, 0.1]
    assert leftovers(tmp_path) == []


def test_a_file_that_stays_locked_raises_and_keeps_the_old_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    calls = flaky_replace(monkeypatch, failures=99)
    pauses: list[float] = []
    with pytest.raises(PermissionError):
        atomic_write_text(target, "new", sleep=pauses.append)
    assert len(calls) == atomic_file.REPLACE_ATTEMPTS
    assert len(pauses) == atomic_file.REPLACE_ATTEMPTS - 1
    assert target.read_text(encoding="utf-8") == "old"
    assert leftovers(tmp_path) == []


def test_other_errors_are_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def replace(source: Any, target: Any) -> None:
        calls.append(1)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(atomic_file.os, "replace", replace)
    with pytest.raises(OSError, match="No space"):
        atomic_write_text(tmp_path / "state.json", "new", sleep=lambda _: None)
    assert len(calls) == 1
    assert leftovers(tmp_path) == []


def test_attempts_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        atomic_write_text(tmp_path / "state.json", "new", attempts=0)


def test_kill_switch_is_saved_through_a_brief_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = RiskStateStore(tmp_path / "risk.json")
    risk = RiskEngine(state_store=store)
    flaky_replace(monkeypatch, failures=2)
    monkeypatch.setattr(atomic_file.time, "sleep", lambda _: None)
    risk.trip_kill_switch("test")
    assert RiskStateStore(tmp_path / "risk.json").load().kill_switch


def test_kill_switch_save_failure_is_not_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    risk = RiskEngine(state_store=RiskStateStore(tmp_path / "risk.json"))
    flaky_replace(monkeypatch, failures=99)
    monkeypatch.setattr(atomic_file.time, "sleep", lambda _: None)
    with pytest.raises(PermissionError):
        risk.trip_kill_switch("test")
    assert risk.kill_switch  # still on in memory, even though the save failed
