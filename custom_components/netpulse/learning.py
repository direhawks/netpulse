"""Bounded learning from successful full tests, per entry and direction."""

from statistics import median

from .engine import MIB, stream_modes
from .routing import path_identity


def candidates(cfg, key):
    counts = [4, 8, 12, 16]
    if key == "download" and cfg.get("backend") == "librespeed":
        available = cfg["limit"] * 1_000_000 // MIB
        return [n for n in counts if n <= available] or [available]
    return counts


def current(cfg, saved):
    """Reuse only comparable samples. Schedule and display edits are harmless."""
    signature = [cfg.get(k) for k in (
        "interface", "asn", "backend", "server", "profile", "limit", "adaptive"
    )] + path_identity(cfg)
    state = {"signature": signature}
    for key, mode in stream_modes(cfg).items():
        if mode == "auto" and saved.get("signature") == signature and key in saved:
            state[key] = saved[key]
    return state


def planned(cfg, state, key):
    """None requests one short calibration before the first full sample."""
    if cfg.get("backend") == "auto":
        return 16
    options = candidates(cfg, key)
    if len(options) == 1:
        return options[0]
    history = state.get(key, {})
    if "selected" in history:
        return history["selected"]
    samples = history.get("samples", {})
    if not samples:
        return None
    return min(options, key=lambda count: len(samples.get(str(count), [])))


def update(cfg, state, result):
    updated = current(cfg, state)
    if cfg.get("backend") == "auto":
        return updated
    for key, mode in stream_modes(cfg).items():
        if result.get(key + "_degraded") or mode != "auto" or key + "_streams" not in result:
            continue
        history = updated.get(key, {})
        speed = result[key]
        if "selected" in history:
            recent = history["recent"]
            if speed < median(recent) * 0.8:
                drops = history.get("drops", 0) + 1
                updated[key] = (dict(history, drops=drops) if drops < 3
                                else {"recalibrate": True})
            else:
                updated[key] = dict(history, recent=recent[-6:] + [speed], drops=0)
            continue

        samples = dict(history.get("samples", {}))
        count = str(result[key + "_streams"])
        samples[count] = samples.get(count, []) + [speed]
        updated[key] = {"samples": samples}
        options = candidates(cfg, key)
        if all(len(samples.get(str(n), [])) >= 3 for n in options):
            rates = {n: median(samples[str(n)]) for n in options}
            threshold = max(rates.values()) * 0.95
            best = min(n for n, rate in rates.items() if rate >= threshold)
            updated[key] = {"selected": best, "recent": samples[str(best)], "drops": 0}
    return updated
