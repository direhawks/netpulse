"""One recent sizing hint per direction. No separate calibration or rotation."""

from .engine import MIB, stream_modes
from .routing import path_identity


def current(cfg, saved):
    signature = [cfg.get(k) for k in (
        "interface", "asn", "backend", "server", "profile", "limit", "adaptive"
    )] + path_identity(cfg)
    state = {"signature": signature}
    for key, mode in stream_modes(cfg).items():
        hint = saved.get(key, {}).get("lanes")
        if mode == "auto" and saved.get("signature") == signature and hint in (2, 4):
            state[key] = {"lanes": hint}
    return state


def planned(cfg, state, key):
    lanes = state.get(key, {}).get("lanes", 4)
    if key == "download" and cfg.get("backend") == "librespeed":
        return min(lanes, cfg["limit"] * 1_000_000 // MIB)
    return lanes


def update(cfg, state, result):
    state = current(cfg, state)
    if result.get("method") == "cloudflare_p90":
        return state
    if cfg.get("backend") == "auto":
        return state
    for key, mode in stream_modes(cfg).items():
        if mode == "auto" and key in result and not result.get(key + "_degraded"):
            state[key] = {"lanes": 2 if result[key] < 30 else 4}
    return state
