from __future__ import annotations

import logging
import shutil
from pathlib import Path

import yaml

from trading_bot.backtest.engine import run_backtest
from trading_bot.config.settings import ROOT, load_yaml
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.strategies.spec_engine import STRATEGY_NAME_RE, load_spec, spec_fingerprint

REGISTRY = ROOT / "trading_bot/strategies/registry.yaml"
UNIVERSE_FILE = ROOT / "trading_bot/config/universe.yaml"
SPECS_DIR = ROOT / "trading_bot/strategies/specs"

_log = logging.getLogger("trading_bot.intake")


def _spec_path(name: object) -> Path:
    """Path of a stored spec. Rejects any name that is not a safe slug or that
    would resolve outside SPECS_DIR (path traversal)."""
    if not isinstance(name, str) or not STRATEGY_NAME_RE.fullmatch(name):
        raise ValueError(
            f"Invalid strategy name {name!r}: use lowercase letters, digits and hyphens"
        )
    path = SPECS_DIR / f"{name}.yaml"
    if path.resolve().parent != SPECS_DIR.resolve():
        raise ValueError(f"Invalid strategy name {name!r}: escapes the specs directory")
    return path


def _approved_content_matches(name: object, entry: dict, universe: set[str]) -> bool:
    """True only if the spec file on disk still has the fingerprint that was
    approved. Missing fingerprint, missing or unparseable file: not eligible."""
    expected = entry.get("content_sha256")
    if not expected:
        _log.warning("Strategy %r has no content fingerprint; not eligible", name)
        return False
    try:
        spec = load_spec(_spec_path(name), universe)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
        _log.warning(
            "Strategy %r spec cannot be loaded (%s); not eligible", name, type(error).__name__
        )
        return False
    if spec_fingerprint(spec) != expected:
        _log.warning("Strategy %r spec changed since approval; not eligible", name)
        return False
    return True


def _read_registry() -> dict:
    with REGISTRY.open(encoding="utf-8") as file:
        return yaml.safe_load(file) or {"strategies": {}}


def _write_registry(registry: dict) -> None:
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(yaml.safe_dump(registry, sort_keys=False), encoding="utf-8")


def import_strategy(path: str | Path, allow_shorts: bool = False) -> dict:
    universe = set(load_yaml(UNIVERSE_FILE)["symbols"])
    spec = load_spec(path, universe, allow_shorts)
    target = _spec_path(spec.name)
    fingerprint = spec_fingerprint(spec)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not (target.exists() and Path(path).resolve() == target.resolve()):
        shutil.copyfile(path, target)
    registry = _read_registry()
    existing = registry["strategies"].get(spec.name)
    if existing is None or existing.get("version") != spec.version:
        registry["strategies"][spec.name] = {
            "version": spec.version,
            "status": "CANDIDATE",
            "holdout_uses": [],
            "reason": "Imported; validation required.",
            "content_sha256": fingerprint,
        }
    elif existing.get("content_sha256") != fingerprint:
        # Same version, different rules: the approval no longer applies. The
        # holdout record is kept, so re-validation needs a version bump.
        existing.update(
            status="CANDIDATE",
            reason="Spec content changed without a version bump; bump the version to re-validate.",
            content_sha256=fingerprint,
        )
    _write_registry(registry)
    return registry["strategies"][spec.name]


def validate_strategy(
    name: str,
    bars: list[dict],
    *,
    fees: FeeSchedule = ZERO_FEE_MODEL,
    starting_equity: float = 100.0,
) -> dict:
    spec_path = _spec_path(name)
    universe = set(load_yaml(UNIVERSE_FILE)["symbols"])
    spec = load_spec(spec_path, universe)
    fingerprint = spec_fingerprint(spec)
    registry = _read_registry()
    item = registry["strategies"].get(name)
    if item is None or item["version"] != spec.version:
        item = {"version": spec.version, "status": "CANDIDATE", "holdout_uses": []}
    elif item.get("content_sha256") != fingerprint:
        item = {**item, "status": "CANDIDATE"}
    item["content_sha256"] = fingerprint
    if any(entry["version"] == spec.version for entry in item.get("holdout_uses", [])):
        raise ValueError("The locked holdout has already been used for this strategy version")
    # Refuse before running: a zero-fee result means nothing and would use up
    # the once-per-version holdout (ROADMAP 0.8).
    if fees.is_unconfigured:
        raise ValueError(
            "Validation refused: fees are not configured (every fee value is zero). "
            "Fill in trading_bot/config/fees.yaml first."
        )
    trading_dates = sorted({bar["timestamp"].date() for bar in bars})
    reasons = []
    if len(trading_dates) < 5:
        raise ValueError(
            "At least five distinct trading dates are required for an isolated holdout"
        )
    split = max(1, int(len(trading_dates) * 0.8))
    train_dates, holdout_dates = set(trading_dates[:split]), set(trading_dates[split:])
    train_bars = [bar for bar in bars if bar["timestamp"].date() in train_dates]
    holdout_bars = [bar for bar in bars if bar["timestamp"].date() in holdout_dates]
    report = run_backtest(spec, train_bars, starting_equity=starting_equity, fees=fees)
    holdout_report = run_backtest(spec, holdout_bars, starting_equity=starting_equity, fees=fees)
    if report.trades < 50:
        reasons.append("fewer than 50 trades")
    if report.net_return_pct <= 0:
        reasons.append("net return after fees is not positive")
    if report.fee_skipped_pct > 50:
        reasons.append("most trades were skipped for fees")
    if report.net_return_pct > 0 and holdout_report.net_return_pct <= 0:
        reasons.append("results collapse out-of-sample on the locked holdout")

    train_date_list = sorted(train_dates)
    fold_size = max(1, len(train_date_list) // 3)
    walk_forward = []
    for offset in range(0, len(train_date_list), fold_size):
        fold_dates = set(train_date_list[offset : offset + fold_size])
        fold_bars = [bar for bar in train_bars if bar["timestamp"].date() in fold_dates]
        if fold_bars:
            fold_report = run_backtest(spec, fold_bars, starting_equity=starting_equity, fees=fees)
            walk_forward.append(
                {
                    "dates": len(fold_dates),
                    "net_return_pct": fold_report.net_return_pct,
                    "trades": fold_report.trades,
                }
            )

    robustness = []
    for indicator_id, parameters in (spec.params_ranges or {}).items():
        if not isinstance(parameters, dict):
            continue
        for parameter, values in parameters.items():
            if isinstance(values, dict) and {"min", "max", "step"} <= values.keys():
                step = values["step"]
                if step <= 0 or values["max"] < values["min"]:
                    raise ValueError(f"Invalid parameter range for {indicator_id}.{parameter}")
                values = [
                    values["min"] + step * index
                    for index in range(int((values["max"] - values["min"]) / step) + 1)
                ]
            if not isinstance(values, list):
                continue
            for value in values:
                variant = spec.model_copy(deep=True)
                matched = False
                for indicator in variant.indicators:
                    if indicator.id == indicator_id:
                        indicator.params[parameter] = value
                        matched = True
                        break
                if matched:
                    variant_report = run_backtest(
                        variant, train_bars, starting_equity=starting_equity, fees=fees
                    )
                    robustness.append(
                        {
                            "indicator": indicator_id,
                            "parameter": parameter,
                            "value": value,
                            "net_return_pct": variant_report.net_return_pct,
                        }
                    )
    if (
        len(robustness) >= 2
        and sum(item["net_return_pct"] > 0 for item in robustness) < len(robustness) / 2
    ):
        reasons.append("profit appears only in a narrow parameter range")
    status = "REJECTED" if reasons else "BACKTEST_PASS"
    item.update(
        status=status, reason="; ".join(reasons) if reasons else "Validation criteria passed."
    )
    item.setdefault("holdout_uses", []).append(
        {
            "version": spec.version,
            "period_start": str(min(holdout_dates)),
            "period_end": str(max(holdout_dates)),
        }
    )
    registry["strategies"][name] = item
    _write_registry(registry)
    return {
        "status": status,
        "reasons": reasons,
        "report": report.to_dict(),
        "walk_forward": walk_forward,
        "parameter_robustness": robustness,
        "locked_holdout": holdout_report.to_dict(),
    }


def eligible_strategies(mode: str) -> list[str]:
    threshold = {"paper": {"PAPER_APPROVED", "LIVE_APPROVED"}, "live": {"LIVE_APPROVED"}}
    registry = _read_registry()
    universe = set(load_yaml(UNIVERSE_FILE)["symbols"])
    return [
        name
        for name, entry in registry["strategies"].items()
        if entry.get("status") in threshold[mode]
        and _approved_content_matches(name, entry, universe)
    ]
