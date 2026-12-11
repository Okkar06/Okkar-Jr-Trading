from __future__ import annotations

import copy
import hashlib
import logging
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from trading_bot.backtest.engine import BacktestReport, run_backtest
from trading_bot.config.loaders import (
    BacktestConfig,
    WalkForwardConfig,
    load_backtest,
    load_universe,
)
from trading_bot.config.settings import ROOT
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.intake import registry as registry_file
from trading_bot.intake.registry import RegistryError, Status
from trading_bot.market import ET
from trading_bot.strategies.spec_engine import (
    STRATEGY_NAME_RE,
    StrategySpec,
    load_spec,
    rules_fingerprint,
    spec_fingerprint,
)

REGISTRY = ROOT / "trading_bot/strategies/registry.yaml"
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
    """The validated registry (trading_bot/intake/registry.py). Raises
    RegistryError if the file cannot be trusted."""
    return registry_file.read(REGISTRY)


def _write_registry(registry: dict, before: dict) -> None:
    """Write after validation; refuses to create or change an approval."""
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    registry_file.write(REGISTRY, before, registry)


def import_strategy(path: str | Path, allow_shorts: bool = False) -> dict:
    universe = set(load_universe().symbols)
    spec = load_spec(path, universe, allow_shorts)
    target = _spec_path(spec.name)
    fingerprint = spec_fingerprint(spec)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not (target.exists() and Path(path).resolve() == target.resolve()):
        shutil.copyfile(path, target)
    registry = _read_registry()
    before = copy.deepcopy(registry)
    existing = registry["strategies"].get(spec.name)
    if existing is None or existing.get("version") != spec.version:
        registry["strategies"][spec.name] = {
            "version": spec.version,
            "status": "CANDIDATE",
            # Every earlier holdout use stays on record: a new version with the
            # same rules may not run the locked holdout again (ROADMAP 11/12).
            "holdout_uses": (existing or {}).get("holdout_uses", []),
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
    _write_registry(registry, before)
    return registry["strategies"][spec.name]


MIN_TRADING_DATES = 5


def _et_date(bar: dict) -> date:
    return bar["timestamp"].astimezone(ET).date()


def _bars_on(bars: list[dict], dates: set[date]) -> list[dict]:
    return [bar for bar in bars if _et_date(bar) in dates]


def _data_fingerprint(bars: list[dict]) -> str:
    """SHA-256 of the holdout bars (timestamps and OHLCV), recorded with the
    holdout use so the exact data that was spent is on file."""
    digest = hashlib.sha256()
    for bar in bars:
        digest.update(
            "|".join(
                str(bar[key]) for key in ("timestamp", "open", "high", "low", "close", "volume")
            ).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def _holdout_used(item: dict, version: str, fingerprint: str, rules: str) -> bool:
    """The holdout is spent once per set of trading rules: a use with the same
    rules hash, the same full content hash, or (older records) the same
    version refuses. Bumping only the version does not free it."""
    return any(
        use.get("rules_sha256") == rules
        or use.get("content_sha256") == fingerprint
        or use.get("version") == version
        for use in item.get("holdout_uses", [])
    )


def walk_forward_windows(
    dates: list[date], config: WalkForwardConfig
) -> list[tuple[list[date], list[date]]]:
    """Rolling (train, test) windows over sorted dates: `train_days` followed
    by `test_days`, moving forward `step_days` each time. Only complete
    windows; the test dates of a window never come before its train dates."""
    windows = []
    start = 0
    size = config.train_days + config.test_days
    while start + size <= len(dates):
        train = dates[start : start + config.train_days]
        test = dates[start + config.train_days : start + size]
        windows.append((train, test))
        start += config.step_days
    return windows


def _robustness_variants(spec: StrategySpec) -> list[tuple[str, str, object, StrategySpec]]:
    variants = []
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
                for indicator in variant.indicators:
                    if indicator.id == indicator_id:
                        indicator.params[parameter] = value
                        variants.append((indicator_id, parameter, value, variant))
                        break
    return variants


def validate_strategy(
    name: str,
    bars: list[dict],
    *,
    fees: FeeSchedule = ZERO_FEE_MODEL,
    starting_equity: float = 100.0,
    config: BacktestConfig | None = None,
) -> dict:
    """Validate a stored spec (ROADMAP 11). Dates are New York trading dates.

    - The last `holdout_fraction` of the dates is the locked holdout: run once
      per set of trading rules (rules hash; a version bump alone does not free
      it), and recorded with its dates and a fingerprint of the data.
    - Walk-forward: rolling train/test windows over the dates before the
      holdout. The spec has no fitted parameters, so each test window is an
      out-of-sample result. Every parameter variant runs on every window too.
    - Every backtest runs through the paper execution path (backtest/engine.py).
    A strategy passes only if no rejection reason applies; the bot never
    promotes it further (only the human approves paper or live).
    """
    config = config or load_backtest()
    spec_path = _spec_path(name)
    universe = set(load_universe().symbols)
    spec = load_spec(spec_path, universe)
    fingerprint = spec_fingerprint(spec)
    rules = rules_fingerprint(spec)
    registry = _read_registry()
    before = copy.deepcopy(registry)
    item = registry["strategies"].get(name)
    if item is None or item["version"] != spec.version:
        item = {
            "version": spec.version,
            "status": "CANDIDATE",
            "holdout_uses": (item or {}).get("holdout_uses", []),
        }
    elif item.get("content_sha256") != fingerprint:
        item = {**item, "status": "CANDIDATE"}
    item["content_sha256"] = fingerprint
    if _holdout_used(item, spec.version, fingerprint, rules):
        raise ValueError(
            "The locked holdout has already been used for this strategy version or content"
        )
    # Refuse before running: a zero-fee result means nothing and would use up
    # the once-per-version holdout (ROADMAP 0.8).
    if fees.is_unconfigured:
        raise ValueError(
            "Validation refused: fees are not configured (every fee value is zero). "
            "Fill in trading_bot/config/fees.yaml first."
        )
    trading_dates = sorted({_et_date(bar) for bar in bars})
    if len(trading_dates) < MIN_TRADING_DATES:
        raise ValueError(
            "At least five distinct trading dates are required for an isolated holdout"
        )
    split = max(1, int(len(trading_dates) * (1 - config.holdout_fraction)))
    train_list, holdout_list = trading_dates[:split], trading_dates[split:]
    train_bars = _bars_on(bars, set(train_list))
    holdout_bars = _bars_on(bars, set(holdout_list))

    def backtest(strategy: StrategySpec, dates: list[date]) -> BacktestReport:
        return run_backtest(
            strategy, _bars_on(train_bars, set(dates)), starting_equity=starting_equity, fees=fees
        )

    reasons = []
    report = run_backtest(spec, train_bars, starting_equity=starting_equity, fees=fees)
    holdout_report = run_backtest(spec, holdout_bars, starting_equity=starting_equity, fees=fees)
    if report.trades < config.min_trades:
        reasons.append(f"fewer than {config.min_trades} trades")
    if report.net_return_pct <= 0:
        reasons.append("net return after fees is not positive")
    if report.fee_skipped_pct > config.max_fee_skipped_pct:
        reasons.append("most trades were skipped for fees")
    if report.net_return_pct > 0 and holdout_report.net_return_pct <= 0:
        reasons.append("results collapse out-of-sample on the locked holdout")

    windows = walk_forward_windows(train_list, config.walk_forward)
    walk_forward: list[dict[str, Any]] = []
    for train, test in windows:
        train_report, test_report = backtest(spec, train), backtest(spec, test)
        walk_forward.append(
            {
                "train_start": str(train[0]),
                "train_end": str(train[-1]),
                "test_start": str(test[0]),
                "test_end": str(test[-1]),
                "train_net_return_pct": train_report.net_return_pct,
                "test_net_return_pct": test_report.net_return_pct,
                "test_trades": test_report.trades,
            }
        )
    needed = config.walk_forward.train_days + config.walk_forward.test_days
    if not windows:
        reasons.append(
            f"not enough dates for a walk-forward window ({needed} needed before the holdout)"
        )
    else:
        profitable = sum(window["test_net_return_pct"] > 0 for window in walk_forward)
        if profitable < config.walk_forward.min_profitable_test_windows * len(windows):
            reasons.append(
                f"only {profitable} of {len(windows)} walk-forward test windows "
                "are profitable after fees"
            )

    robustness: list[dict[str, Any]] = []
    for indicator_id, parameter, value, variant in _robustness_variants(spec):
        variant_report = run_backtest(
            variant, train_bars, starting_equity=starting_equity, fees=fees
        )
        robustness.append(
            {
                "indicator": indicator_id,
                "parameter": parameter,
                "value": value,
                "net_return_pct": variant_report.net_return_pct,
                "test_window_net_return_pct": [
                    backtest(variant, test).net_return_pct for _, test in windows
                ],
            }
        )
    if (
        len(robustness) >= 2
        and sum(entry["net_return_pct"] > 0 for entry in robustness) < len(robustness) / 2
    ):
        reasons.append("profit appears only in a narrow parameter range")
    status = "REJECTED" if reasons else "BACKTEST_PASS"
    item.update(
        status=status, reason="; ".join(reasons) if reasons else "Validation criteria passed."
    )
    item.setdefault("holdout_uses", []).append(
        {
            "version": spec.version,
            "content_sha256": fingerprint,
            "rules_sha256": rules,
            "period_start": str(holdout_list[0]),
            "period_end": str(holdout_list[-1]),
            "data_sha256": _data_fingerprint(holdout_bars),
        }
    )
    registry["strategies"][name] = item
    _write_registry(registry, before)
    return {
        "status": status,
        "reasons": reasons,
        "report": report.to_dict(),
        "walk_forward": walk_forward,
        "parameter_robustness": robustness,
        "locked_holdout": holdout_report.to_dict(),
    }


def eligible_strategies(mode: str) -> list[str]:
    """Strategies the human approved for `mode` whose spec file still has the
    approved content. Fail closed: an invalid registry makes none eligible."""
    threshold = {
        "paper": {Status.PAPER_APPROVED, Status.LIVE_APPROVED},
        "live": {Status.LIVE_APPROVED},
    }
    try:
        registry = _read_registry()
    except RegistryError as error:
        _log.error("Strategy registry refused (%s); no strategy is eligible", error)
        return []
    universe = set(load_universe().symbols)
    return [
        name
        for name, entry in registry["strategies"].items()
        if entry.get("status") in threshold[mode]
        and _approved_content_matches(name, entry, universe)
    ]
