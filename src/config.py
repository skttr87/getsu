"""
Configuration Management for Getsu.
Saves and loads user audio preferences to config.json.
"""
import os
import json
import copy
from typing import Dict, Any

APP_VERSION: str = "1.4.2"

DEFAULT_CONFIG: Dict[str, Any] = {
    "version": APP_VERSION,

    "input_device_id": None,
    "input_device_name": None,
    "output_device_id": None,
    "output_device_name": None,
    "denoise_enabled": True,
    "high_pass_filter": True,       # 80Hz rumble filter (crucial for laptop cooling pad)
    "hpf_cutoff_hz": 80.0,          # High-pass filter cutoff frequency in Hz
    "vad_threshold": 0.70,          # Tuned for cooling pad noise rejection (0.0 to 1.0)
    "vad_close_threshold": 0.52,    # Hysteresis close threshold preserving unvoiced consonants
    "vad_hangover_ms": 320.0,       # Extended hold time across natural pauses and breaths
    "vad_decay_ms": 80.0,           # Smooth natural fade to pure silence
    "vad_onset_threshold": 0.35,    # Low-threshold trigger for initial unvoiced consonants
    "vad_onset_snr_db": 10.0,        # Required dB rise above noise floor for fast onset
    "vad_floor_gain": 0.06,         # Noise gate floor / expander range ~ -24.4 dB, eliminates pop/harsh boundary steps
    "output_gain": 1.08,            # Post-RNNoise make-up gain (+0.7 dB)
    "mic_boost_db": 0,              # Authoritative microphone boost setting (0, 5, 10, 15 dB)
    "auto_level": False,            # Staged dynamic speech leveler (default False in v1.2.9)
    "music_mode": False,            # Performance / Music mode (bypasses RNNoise, 800ms natural sustain)
    "is_swapped": False,            # Tracks if Windows default mic is currently CABLE Output
    "original_mic_id": None,        # Stores Windows CoreAudio endpoint GUID string of physical mic
    "auto_route": True,             # Settings toggle: Auto-Route to Apps (switch default mic when active)
    "preclip_knee": 0.95,           # Soft pre-clip knee before RNNoise (1.0 = stage off)
    "stereo_downmix": "auto",       # "auto": use the live channel for dead or inverted stereo mics; "average": (L+R)/2
    "vad_floor_tilt_hz": 0.0,       # 0 = off. Above 0: closed-gate path is low-passed at this frequency (more HF cut)
    "rnnoise_dry_mix_db": None,     # null = off. A number (e.g. -24) mixes the delayed pre-RNNoise signal back while the gate is open
    "was_running_on_exit": False,   # True when noise cancellation was on at the last exit; a Start with Windows launch resumes it
    "last_physical_playback_id": None,  # Endpoint ID of the last physical default playback device; the cable guard switches back to it
    "mic_level_raised": [],  # Endpoint IDs of microphones whose low level Getsu raised once (mic_level.py); never again after
    "cable_installed_by_getsu": False,  # True when Getsu installed VB-CABLE: its endpoints are hidden while Getsu is closed
    "echo_cancel": "auto",          # Echo cancellation: "auto" (on when the default output is speakers) or "off" (src/echo_policy.py)
}

import sys
import time
import tempfile

def get_config_path() -> str:
    """
    Determines writable path for config.json.
    - Source / dev mode: uses %APPDATA%\\Getsu-dev\\config.json (the repo-root config.json is the tracked template)
    - Frozen portable mode: if directory next to getsu.exe is writable, uses it.
    - Frozen installed mode: uses %APPDATA%\\Getsu\\config.json.
    """
    if getattr(sys, 'frozen', False):
        app_dir = os.path.dirname(sys.executable)
        local_cfg = os.path.join(app_dir, "config.json")
        # Check if local directory is writable (e.g. portable / user folder)
        try:
            test_file = os.path.join(app_dir, f".write_test_{os.getpid()}")
            with open(test_file, "w") as f:
                f.write("1")
            os.remove(test_file)
            return local_cfg
        except Exception:
            pass

        # Standard Windows Installed Application Mode: %APPDATA%\Getsu\config.json
        appdata_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Getsu")
        try:
            os.makedirs(appdata_dir, exist_ok=True)
        except Exception:
            pass
        user_cfg = os.path.join(appdata_dir, "config.json")

        # Migrate local config if user config does not exist yet
        if not os.path.exists(user_cfg) and os.path.exists(local_cfg):
            try:
                import shutil
                shutil.copy2(local_cfg, user_cfg)
            except Exception:
                pass

        return user_cfg
    else:
        # Dev mode: the repo-root config.json is tracked and the release script commits it, so developer runs
        # keep their settings in %APPDATA%\Getsu-dev instead.
        dev_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Getsu-dev")
        try:
            os.makedirs(dev_dir, exist_ok=True)
        except Exception:
            pass
        return os.path.join(dev_dir, "config.json")


CONFIG_FILE = get_config_path()


MIC_BOOST_STEPS = (0, 5, 10, 15)
ECHO_CANCEL_VALUES = ("auto", "off")
# vad_threshold is a speech probability, so only 0..1 is meaningful. The Settings slider shows 0.40-0.90 and draws a
# stored value outside that range at the nearest end without changing it.
VAD_THRESHOLD_RANGE = (0.0, 1.0)


def sanitize_config(cfg: Dict[str, Any]) -> bool:
    """
    Replaces values the app cannot use with safe ones, in place. Returns True when something changed.
    - mic_boost_db must be one of MIC_BOOST_STEPS; anything else (null, text, 7) becomes 0.
    - vad_threshold must be a number between 0 and 1 (clamped); a non-number becomes 0.70.
    """
    changed = False
    boost = cfg.get("mic_boost_db")
    if isinstance(boost, bool) or not isinstance(boost, (int, float)) or boost not in MIC_BOOST_STEPS:
        cfg["mic_boost_db"] = 0
        changed = True
    elif not isinstance(boost, int):
        cfg["mic_boost_db"] = int(boost)
        changed = True

    vad = cfg.get("vad_threshold")
    if isinstance(vad, bool) or not isinstance(vad, (int, float)):
        cfg["vad_threshold"] = 0.70
        changed = True
    else:
        lo, hi = VAD_THRESHOLD_RANGE
        clamped = min(hi, max(lo, float(vad)))
        if clamped != vad:
            cfg["vad_threshold"] = clamped
            changed = True

    # A missing key is added by the load_config migration; only a present but unusable value is repaired here.
    raised = cfg.get("mic_level_raised", [])
    if not isinstance(raised, list) or not all(isinstance(i, str) for i in raised):
        cfg["mic_level_raised"] = [i for i in raised if isinstance(i, str)] if isinstance(raised, list) else []
        changed = True

    # echo_cancel must be "auto" or "off"; anything else (null, a number, a typo) becomes "auto".
    echo = cfg.get("echo_cancel", "auto")
    if echo not in ECHO_CANCEL_VALUES:
        cfg["echo_cancel"] = "auto"
        changed = True
    return changed


def load_config() -> Dict[str, Any]:
    """Loads configuration from config.json or returns defaults."""
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG)

    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Ensure all default keys exist
        merged = copy.deepcopy(DEFAULT_CONFIG)
        merged.update(data)

        # Automatic Migration: Upgrade legacy configs
        migrated = False

        # v1.2.9: Explicitly purge dead and contradictory keys
        for legacy_key in ("vad_cold_start_gain", "mute", "mic_gain", "app_name"):
            if legacy_key in merged:
                merged.pop(legacy_key, None)
                migrated = True

        if merged.get("vad_onset_snr_db") in (4.0, 5.0, 6.0, 7.0, 8.0):
            merged["vad_onset_snr_db"] = 10.0
            migrated = True
        if merged.get("vad_onset_threshold") in (None, 0.30):
            merged["vad_onset_threshold"] = 0.35
            migrated = True
        if "vad_floor_gain" not in data or data.get("vad_floor_gain") in (None, 0.02, 0.03, 0.035, 0.04):
            merged["vad_floor_gain"] = 0.06
            migrated = True
        if "music_mode" not in data:
            merged["music_mode"] = False
            migrated = True
        # Configs saved without the pre-clip knee key get the current default (0.95).
        if "preclip_knee" not in data:
            merged["preclip_knee"] = 0.95
            migrated = True
        if "stereo_downmix" not in data:
            merged["stereo_downmix"] = "auto"
            migrated = True
        if "was_running_on_exit" not in data:
            merged["was_running_on_exit"] = False
            migrated = True
        if "last_physical_playback_id" not in data:
            merged["last_physical_playback_id"] = None
            migrated = True
        if "mic_level_raised" not in data:
            merged["mic_level_raised"] = []
            migrated = True
        if "cable_installed_by_getsu" not in data:
            merged["cable_installed_by_getsu"] = False
            migrated = True
        # M2.7 (v1.4.1): echo cancellation is on by default ("auto") for configs saved before the key existed.
        if "echo_cancel" not in data:
            merged["echo_cancel"] = "auto"
            migrated = True

        # Repair values the app cannot use instead of failing at start-up (older builds could save
        # mic_boost_db as null from the boost buttons).
        if sanitize_config(merged):
            migrated = True

        # v1.2.6 migration (handles stale close thresholds, hangovers, and version bump)
        try:
            from src.config_migration_v126 import migrate_v126
            if migrate_v126(data, merged):
                migrated = True
        except ImportError:
            try:
                from config_migration_v126 import migrate_v126
                if migrate_v126(data, merged):
                    migrated = True
            except Exception:
                pass

        if merged.get("version") != DEFAULT_CONFIG["version"]:
            merged["version"] = DEFAULT_CONFIG["version"]
            migrated = True

        if migrated:
            save_config(merged)

        return merged
    except Exception as e:
        print(f"[WARN] Failed to load config.json ({e}), using defaults.")
        return copy.deepcopy(DEFAULT_CONFIG)


import threading

_config_lock = threading.Lock()


def save_config(config_data: Dict[str, Any]) -> bool:
    """
    Atomically saves configuration data to config.json using temp-file swap
    with exponential backoff for transient Windows Defender / antivirus file inspection locks.
    Thread-safe against concurrent saves and in-flight dictionary mutations.
    """
    with _config_lock:
        data_copy = copy.deepcopy(config_data)
        try:
            config_dir = os.path.dirname(CONFIG_FILE)
            temp_fd, temp_path = tempfile.mkstemp(dir=config_dir, suffix=".tmp")
            try:
                with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
                    json.dump(data_copy, f, indent=4)

                # 3-attempt exponential backoff retry for transient antivirus file locks (WinError 32)
                for attempt in range(3):
                    try:
                        os.replace(temp_path, CONFIG_FILE)
                        return True
                    except PermissionError:
                        if attempt == 2:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            except Exception:
                try:
                    if os.path.exists(temp_path):
                        os.unlink(temp_path)
                except Exception:
                    pass
                raise
        except Exception as e:
            print(f"[ERROR] Failed to save config.json: {e}")
            return False
