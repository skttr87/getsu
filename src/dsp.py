"""
Digital Signal Processing (DSP) Module for Getsu.
Features:
- Biquad High-Pass Filter (80Hz Butterworth rumble filter for cooling pads / desk bumps)
- Adaptive Soft-Knee Noise Gate with Hangover (eliminates cooling pad fan hiss between words)
- RMS / Peak level metering
- Smooth Peak Soft-Limiter

v1.2.6 gate changes:
- Voiced-burst flutter detection (tracks voiced frames < 150 ms inside bursts).
- AdaptiveNoiseGate.reset() / recalibrate() for clean mute and device-change handling.
- Speech-guarded startup ambient profiler (median of non-speech frames).
- Guarded dual-rate noise-floor tracking with a per-frame rise cap (0.5 dB) and lower clamp (-75 dBFS).
"""
import math
import threading
from typing import Tuple, Optional, Any
import numpy as np

# Names the tests and the live engine import through this module are re-exported here (see tests/test_dsp.py,
# tests/test_m12_hotpath.py, tests/test_m2_sound.py); the rest are imported from their own modules.
from src.dsp_filters import HighPassFilter, _design_tilt_fir  # noqa: F401  re-export
from src.dsp_gate import (_S_CURVE_TABLE_480, AdaptiveNoiseGate)  # noqa: F401  re-export
from src.dsp_dynamics import (  # noqa: F401  re-exports
    calculate_levels, PRECLIP_KNEE_DEFAULT, soft_preclip, soft_limit, TS_RADIUS,
    TS_SKIP_SPEECH_PROB, _TS_BELL, TransientSuppressor, SpeechLeveler
)
from src.dsp_input import (InputDownmixer, DryBlend)  # noqa: F401  re-export
from src import dsp_native


_tls = threading.local()


def _scale_scratch(n: int) -> np.ndarray:
    """Per-thread float32 scratch for the RNNoise input scaling (the live engine and the voice test run on different threads)."""
    buf = getattr(_tls, "scale", None)
    if buf is None or buf.shape[0] != n:
        buf = np.empty(n, dtype=np.float32)
        _tls.scale = buf
    return buf


def _levels_scratch() -> np.ndarray:
    """Per-thread float64 [peak, rms] output of the native pre-stage."""
    buf = getattr(_tls, "levels", None)
    if buf is None:
        buf = np.zeros(2, dtype=np.float64)
        _tls.levels = buf
    return buf


def _levels_db(peak: float, rms: float) -> Tuple[float, float]:
    """Same dBFS conversion as calculate_levels (reference 32767 for PCM-range input, else 1.0)."""
    ref = 32767.0 if peak > 100.0 else 1.0
    peak_db = 20.0 * math.log10(max(peak / ref, 1e-5))
    rms_db = 20.0 * math.log10(max(rms / ref, 1e-5))
    return peak_db, rms_db


def _process_native(
    frame_mono: np.ndarray,
    rnnoise: Optional[Any],
    hpf: HighPassFilter,
    gate: AdaptiveNoiseGate,
    total_gain: float,
    denoise_enabled: bool,
    transient_suppressor: Optional[TransientSuppressor],
    preclip_knee: float,
) -> Tuple[np.ndarray, float, float, float]:
    """
    process_mono_frame on the native core (dspcore.dll): HPF, levels, pre-clip and RNNoise scaling in one call,
    transient suppressor, gain and RNNoise un-scaling in one call; the gate stays in Python; the limiter in one
    call. Three DLL calls per frame plus the RNNoise call itself. Used only when the stage objects were created
    with the DLL (see process_mono_frame).
    """
    n = len(frame_mono)
    frame_in = dsp_native.f32c(frame_mono)
    mono = hpf.buffer_for(n)
    scale_rn = denoise_enabled and rnnoise is not None
    scaled = _scale_scratch(n) if scale_rn else mono
    levels = _levels_scratch()
    dsp_native.pre(hpf._nat, frame_in, mono, scaled, n, preclip_knee, scale_rn, levels)
    input_peak_db, input_rms_db = _levels_db(float(levels[0]), float(levels[1]))

    if scale_rn:
        rn_out, speech_prob = rnnoise.process_frame(scaled)
        src = dsp_native.f32c(rn_out)
        unscale = True
    else:
        speech_prob = min(1.0, max(0.0, (input_rms_db + 45.0) / 20.0))
        src = mono
        unscale = False
    ts_handle = transient_suppressor._nat if transient_suppressor is not None else None
    dsp_native.post(ts_handle, src, mono, n, speech_prob, unscale, total_gain)

    frame_mono = gate.process(mono, speech_prob, input_rms_db=input_rms_db, in_place=True)[0]
    frame_out = dsp_native.f32c(frame_mono)
    dsp_native.soft_limit_inplace(frame_out, 0.85)
    if frame_out is not frame_mono:
        np.copyto(frame_mono, frame_out)
    return frame_mono, speech_prob, input_peak_db, input_rms_db


def process_mono_frame(
    frame_mono: np.ndarray,
    rnnoise: Optional[Any],
    hpf: Optional[HighPassFilter],
    gate: AdaptiveNoiseGate,
    total_gain: float = 1.0,
    denoise_enabled: bool = True,
    leveler: Optional[SpeechLeveler] = None,
    transient_suppressor: Optional[TransientSuppressor] = None,
    mic_boost_db: float = 0.0,
    preclip_knee: float = PRECLIP_KNEE_DEFAULT,
    dry_blend: Optional[DryBlend] = None,
) -> Tuple[np.ndarray, float, float, float]:
    """
    Authoritative single-frame (10ms) DSP processing pipeline shared by both the live stream
    engine and the GUI Voice Test thread.

    Pipeline:
      1. High-Pass Filter (80Hz rumble cut)
      2. Dual-Stage Metering & Headroom Pre-clip (soft-knee ADC plosive protection)
      3. RNNoise Neural Suppression (or energy-derived probability in bypass)
      4. In-Speech Transient De-Clicking (mechanical keyboard / desk thump clamp)
      5. Optional SpeechLeveler (de-stacked voiced auto-gain)
      6. Post-RNNoise Gain Staging
      7. AdaptiveNoiseGate (zero-allocation downward expander)
      8. Transparent Soft-Limiter

    Returns:
      (processed_frame, speech_prob, input_peak_db, input_rms_db)
    """
    # Native core: used when the HPF (and the transient suppressor, if any) was created with the DLL, and
    # the optional leveler and dry blend are off (the defaults). Otherwise the Python stages below run.
    if (
        hpf is not None
        and getattr(hpf, "_nat", None) is not None
        and len(frame_mono) > 0
        and leveler is None
        and dry_blend is None
        and (transient_suppressor is None or getattr(transient_suppressor, "_nat", None) is not None)
    ):
        return _process_native(
            frame_mono, rnnoise, hpf, gate, total_gain, denoise_enabled, transient_suppressor, preclip_knee,
        )

    # 1. High-Pass Filter
    if hpf is not None:
        frame_mono = hpf.process(frame_mono)

    # 2. Dual-Stage Metering & Headroom Pre-clip
    input_peak_db, input_rms_db = calculate_levels(frame_mono)
    frame_mono = soft_preclip(frame_mono, knee=preclip_knee)
    np.clip(frame_mono, -1.0, 1.0, out=frame_mono)
    dry_delayed = dry_blend.push(frame_mono) if dry_blend is not None else None

    # 3. RNNoise Neural Core (scaled into a per-thread scratch buffer, result written back in place)
    speech_prob = 0.0
    if denoise_enabled and rnnoise is not None:
        frame_rn = np.multiply(frame_mono, 32767.0, out=_scale_scratch(len(frame_mono)))
        frame_rn, speech_prob = rnnoise.process_frame(frame_rn)
        np.divide(frame_rn, 32767.0, out=frame_mono)
    else:
        speech_prob = min(1.0, max(0.0, (input_rms_db + 45.0) / 20.0))

    # 4. In-Speech Transient Suppression (in place)
    if transient_suppressor is not None:
        frame_mono = transient_suppressor.process(frame_mono, speech_prob)

    # 5. Dynamic Speech Leveler (if enabled, de-stacking manual mic boost; in place)
    if leveler is not None:
        frame_mono, _ = leveler.process(frame_mono, speech_prob, input_rms_db, mic_boost_db=mic_boost_db)

    # 6. Gain Staging
    if total_gain != 1.0:
        frame_mono *= total_gain

    # 7. Soft-Knee Adaptive Noise Gate
    frame_mono, gate_gain = gate.process(frame_mono, speech_prob, input_rms_db=input_rms_db, in_place=True)

    # 7b. Optional RNNoise dry blend (only while the gate is open; only when RNNoise produced the wet path)
    if dry_delayed is not None and denoise_enabled and rnnoise is not None:
        dry_blend.mix_into(frame_mono, dry_delayed, gate_gain, gate.floor_gain)

    # 8. Soft Saturation Limiter (in place)
    frame_mono = soft_limit(frame_mono, threshold=0.85, out=frame_mono)

    return frame_mono, speech_prob, input_peak_db, input_rms_db
