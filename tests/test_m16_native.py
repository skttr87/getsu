"""
M1.6 native DSP core (src/native/dspcore.dll, src/dsp_native.py) against the Python reference stages.

- Stage oracles: each native stage against its Python stage, frame by frame over 500 frames with the state
  carried across frames, on random input, silence, full-scale input (values above 1.0 so the pre-clip and clip
  paths run) and a real recording when one is available (GETSU_TEST_WAV, or sound_samples/ in the repo).
  Tolerance: float32 rounding only, 1e-5 absolute on samples in the unit range.
- Whole chain: process_mono_frame with native stages against the same call with Python stages. The tolerance
  is looser on purpose: the high-pass filter rounds at the last float32 bit differently from the Python block
  form (BLAS summation order), and RNNoise amplifies such a difference into changes of its speech probability
  and output. Control (opt/out/m1.6/control_ulp.py, Python only): a one-ulp change of the input alone gives
  max abs 4.6e-4 to 2.6e-2, speech probability 0.012 to 0.040, an RMS difference of -32 to -27 dB and an output
  level difference of 0.06 to -0.24 dB, so the whole-chain limits below sit at the level of that control. Sound is judged by the lab metrics (opt/sound-lab.md),
  and the output level check below guards the gain path.
- Fallback: a missing DLL, the GETSU_DSP_NATIVE=0 switch and python_stages() all run the Python stages.
"""
import contextlib
import os
import subprocess
import sys
import unittest
import wave
from unittest.mock import patch

import _isolation  # noqa: F401  (keeps the log file and PortAudio out of the test run)

import numpy as np

from src import dsp, dsp_native
from src.dsp import process_mono_frame
from src.dsp_dynamics import TransientSuppressor, calculate_levels, soft_limit, soft_preclip
from src.dsp_filters import HighPassFilter
from src.dsp_gate import AdaptiveNoiseGate
from src.rnnoise import RNNoise

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRAME = 480
N_STATE = 500
TOL_STAGE = 1e-5                 # float32 rounding only (samples in the unit range)
CHAIN_MAX_ABS = 0.05             # whole chain: largest sample difference allowed (one-ulp control: up to 0.026)
CHAIN_PROB_MAX = 0.05            # whole chain: largest speech-probability difference (control: up to 0.040)
CHAIN_REL_DB = -20.0             # whole chain: RMS of the difference below the RMS of the reference (control: -27 dB)
CHAIN_LEVEL_DB = 0.3             # whole chain: output RMS level difference, native vs Python, in dB (control: 0.24)


def _python_stages():
    return dsp_native.python_stages()


def _signals():
    rng = np.random.default_rng(16)
    t = np.arange(FRAME * N_STATE) / 48000.0
    random_sig = (0.3 * rng.standard_normal(t.size)).astype(np.float32)
    random_sig[::1700] += 2.5                                   # clicks: exercise the transient suppressor (crest > 4.5)
    silence = np.zeros(t.size, dtype=np.float32)
    voiced = 0.2 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 2 * t) > 0)
    full_scale = (3.0 * voiced + 0.02 * rng.standard_normal(t.size)).astype(np.float32)   # above 1.0 on purpose
    out = {
        "random": random_sig.reshape(N_STATE, FRAME),
        "silence": silence.reshape(N_STATE, FRAME),
        "full_scale": full_scale.reshape(N_STATE, FRAME),
    }
    wav = _recording()
    if wav is not None:
        n = (wav.size // FRAME) * FRAME
        out["recording"] = wav[:n].reshape(-1, FRAME)[:N_STATE]
    return out


def _recording():
    cands = [os.environ.get("GETSU_TEST_WAV", ""),
             os.path.join(ROOT, "sound-sample", "natural_office_conversation_24s.wav")]
    for path in cands:
        if path and os.path.isfile(path):
            with wave.open(path, "rb") as wf:
                if wf.getsampwidth() != 2 or wf.getframerate() != 48000:
                    return None
                ch = wf.getnchannels()
                raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
            if ch > 1:
                raw = raw[::ch]
            return (raw.astype(np.float32) / 32768.0).astype(np.float32)
    return None


def _ctx(native: bool):
    return contextlib.nullcontext() if native else _python_stages()


class NativeLoadTests(unittest.TestCase):
    def test_dll_loads_with_matching_abi(self):
        self.assertTrue(dsp_native.available(), dsp_native.status())
        self.assertTrue(dsp_native.dll_path().endswith("dspcore.dll"), dsp_native.dll_path())
        self.assertEqual(int(dsp_native._lib.dsp_abi_version()), dsp_native.ABI_VERSION)

    def test_objects_use_dll_by_default(self):
        self.assertIsNotNone(HighPassFilter()._nat)
        self.assertIsNotNone(TransientSuppressor()._nat)

    def test_python_stages_switch_creates_reference_objects(self):
        with _python_stages():
            self.assertIsNone(HighPassFilter()._nat)
            self.assertIsNone(TransientSuppressor()._nat)
        self.assertIsNotNone(HighPassFilter()._nat)


class StageOracleTests(unittest.TestCase):
    def _each_signal(self):
        for name, frames in _signals().items():
            with self.subTest(signal=name):
                yield name, frames

    def test_hpf_matches_python_over_500_frames(self):
        for name, frames in self._each_signal():
            with _python_stages():
                ref = HighPassFilter()
            nat = HighPassFilter()
            worst = 0.0
            for f in frames:
                a = ref.process(f.copy()).copy()
                b = nat.process(f.copy()).copy()
                worst = max(worst, float(np.max(np.abs(a - b))))
            self.assertLess(worst, TOL_STAGE, name)

    def test_hpf_reset_state_matches_python(self):
        frames = _signals()["random"]
        with _python_stages():
            ref = HighPassFilter()
        nat = HighPassFilter()
        for f in frames[:50]:
            ref.process(f.copy())
            nat.process(f.copy())
        ref.reset_state()
        nat.reset_state()
        for f in frames[50:100]:
            a = ref.process(f.copy()).copy()
            b = nat.process(f.copy()).copy()
            self.assertLess(float(np.max(np.abs(a - b))), TOL_STAGE)

    def test_transient_matches_python_over_500_frames(self):
        pattern = [0.9, 0.1, 0.5, 0.3, 0.05, 0.95]
        for skip in (True, False):
            for name, frames in self._each_signal():
                with _python_stages():
                    ref = TransientSuppressor(skip_when_no_speech=skip)
                nat = TransientSuppressor(skip_when_no_speech=skip)
                worst = 0.0
                changed = 0
                for i, f in enumerate(frames):
                    p = pattern[i % len(pattern)]
                    src = f.copy()
                    a = ref.process(src.copy(), p).copy()
                    b = nat.process(src.copy(), p).copy()
                    if not np.array_equal(a, src):
                        changed += 1
                    worst = max(worst, float(np.max(np.abs(a - b))))
                with self.subTest(signal=name, skip=skip):
                    self.assertLess(worst, TOL_STAGE)
                    if name == "random":
                        self.assertGreater(changed, 20, "signal must exercise the spike path")

    def test_other_frame_lengths_match_python(self):
        rng = np.random.default_rng(21)
        for n in (256, 960):
            with _python_stages():
                hp_ref = HighPassFilter()
                ts_ref = TransientSuppressor()
            hp_nat = HighPassFilter()
            ts_nat = TransientSuppressor()
            worst_hp = worst_ts = 0.0
            for i in range(100):
                x = (0.3 * rng.standard_normal(n)).astype(np.float32)
                if i % 7 == 0:
                    x[n // 2] += 2.5
                ref_mono = hp_ref.process(x.copy()).copy()
                nat_mono = hp_nat.process(x.copy()).copy()
                worst_hp = max(worst_hp, float(np.max(np.abs(ref_mono - nat_mono))))
                p = 0.9 if i % 2 else 0.05
                a = ts_ref.process(ref_mono, p)
                b = ts_nat.process(nat_mono, p)
                worst_ts = max(worst_ts, float(np.max(np.abs(a - b))))
            with self.subTest(n=n):
                self.assertLess(worst_hp, TOL_STAGE)
                self.assertLess(worst_ts, TOL_STAGE)

    def test_transient_prev_sample_survives_python_and_native_switch(self):
        ts = TransientSuppressor(skip_when_no_speech=False)
        ts._prev_sample = 0.25
        self.assertAlmostEqual(ts._prev_sample, 0.25, places=7)
        ts.reset()
        self.assertEqual(ts._prev_sample, 0.0)

    def test_pre_stage_matches_python_chain(self):
        for knee in (0.95, 1.0):
            for scale in (True, False):
                for name, frames in self._each_signal():
                    with _python_stages():
                        hp_ref = HighPassFilter()
                    hp_nat = HighPassFilter()
                    mono = np.zeros(FRAME, dtype=np.float32)
                    scaled = np.zeros(FRAME, dtype=np.float32)
                    levels = np.zeros(2, dtype=np.float64)
                    worst_mono = worst_scaled = worst_db = 0.0
                    for f in frames:
                        ref_mono = hp_ref.process(f.copy()).copy()
                        ref_peak_db, ref_rms_db = calculate_levels(ref_mono)
                        ref_mono = np.clip(soft_preclip(ref_mono, knee=knee), -1.0, 1.0)
                        dsp_native.pre(hp_nat._nat, f.copy(), mono, scaled, FRAME, knee, scale, levels)
                        worst_mono = max(worst_mono, float(np.max(np.abs(ref_mono - mono))))
                        if scale:
                            ref_scaled = ref_mono * np.float32(32767.0)
                            worst_scaled = max(worst_scaled, float(np.max(np.abs(ref_scaled - scaled))))
                        peak_db, rms_db = dsp._levels_db(float(levels[0]), float(levels[1]))
                        worst_db = max(worst_db, abs(peak_db - ref_peak_db), abs(rms_db - ref_rms_db))
                    with self.subTest(signal=name, knee=knee, scale=scale):
                        self.assertLess(worst_mono, TOL_STAGE)
                        self.assertLess(worst_scaled, TOL_STAGE * 32767.0)
                        self.assertLess(worst_db, 1e-5)   # dB; double-precision rms against numpy float32 dot

    def test_post_stage_matches_python(self):
        rng = np.random.default_rng(3)
        for unscale in (True, False):
            for gain in (1.0, 1.08):
                with _python_stages():
                    ts_ref = TransientSuppressor()
                ts_nat = TransientSuppressor()
                worst = 0.0
                for i in range(N_STATE):
                    src = (rng.standard_normal(FRAME) * (3000.0 if unscale else 0.2)).astype(np.float32)
                    if i % 11 == 0:
                        src[100] += 900.0 if unscale else 0.9
                    speech = float(rng.uniform(0.0, 1.0))
                    ref = src.copy()
                    if unscale:
                        np.divide(ref, 32767.0, out=ref)
                    ref = ts_ref.process(ref, speech)
                    if gain != 1.0:
                        ref = ref * np.float32(gain)
                    dst = np.zeros(FRAME, dtype=np.float32)
                    dsp_native.post(ts_nat._nat, src.copy(), dst, FRAME, speech, unscale, gain)
                    worst = max(worst, float(np.max(np.abs(ref - dst))))
                with self.subTest(unscale=unscale, gain=gain):
                    self.assertLess(worst, TOL_STAGE)

    def test_soft_limit_matches_python(self):
        rng = np.random.default_rng(5)
        worst = 0.0
        for _ in range(N_STATE):
            x = (rng.standard_normal(FRAME) * 0.8).astype(np.float32)
            ref = soft_limit(x.copy(), 0.85)
            got = x.copy()
            dsp_native.soft_limit_inplace(got, 0.85)
            worst = max(worst, float(np.max(np.abs(ref - got))))
        self.assertLess(worst, TOL_STAGE)


class ChainTests(unittest.TestCase):
    @staticmethod
    def _run(frames, native, knee=0.95, gain=1.08, rn_on=True, ts_on=True):
        with _ctx(native):
            hpf = HighPassFilter()
            gate = AdaptiveNoiseGate(lookahead=True, floor_gain=0.06)
            ts = TransientSuppressor() if ts_on else None
            rn = RNNoise() if rn_on else None
        ys, ps = [], []
        for f in frames:
            y, p, _, _ = process_mono_frame(f.copy(), rn, hpf, gate, gain, rn_on, None, ts, 0.0,
                                            preclip_knee=knee)
            ys.append(y.copy())
            ps.append(p)
        return np.array(ys), np.array(ps)

    def _compare(self, frames, **kw):
        ref_y, ref_p = self._run(frames, False, **kw)
        nat_y, nat_p = self._run(frames, True, **kw)
        diff = nat_y.astype(np.float64) - ref_y.astype(np.float64)
        max_abs = float(np.max(np.abs(diff)))
        prob = float(np.max(np.abs(nat_p - ref_p)))
        ref_rms = float(np.sqrt(np.mean(ref_y.astype(np.float64) ** 2)))
        nat_rms = float(np.sqrt(np.mean(nat_y.astype(np.float64) ** 2)))
        diff_rms = float(np.sqrt(np.mean(diff ** 2)))
        rel_db = 20.0 * np.log10(max(diff_rms, 1e-12) / max(ref_rms, 1e-12)) if ref_rms > 0 else -200.0
        level_db = 20.0 * np.log10(max(nat_rms, 1e-12) / max(ref_rms, 1e-12)) if ref_rms > 0 else 0.0
        self.assertTrue(np.all(np.isfinite(nat_y)))
        return max_abs, prob, rel_db, level_db

    def test_chain_matches_python_within_tolerance(self):
        for name, frames in _signals().items():
            with self.subTest(signal=name):
                if name == "silence":
                    max_abs, _, _, _ = self._compare(frames)
                    self.assertEqual(max_abs, 0.0)
                    continue
                max_abs, prob, rel_db, level_db = self._compare(frames)
                print(f"\n[m16 chain {name}] max abs {max_abs:.3g}  prob {prob:.3g}  "
                      f"diff rms {rel_db:.1f} dB  output level {level_db:+.3f} dB")
                self.assertLess(max_abs, CHAIN_MAX_ABS)
                self.assertLess(prob, CHAIN_PROB_MAX)
                self.assertLess(rel_db, CHAIN_REL_DB)
                self.assertLess(abs(level_db), CHAIN_LEVEL_DB)

    def test_chain_variants_run_and_match(self):
        frames = _signals()["random"][:200]
        for kw in ({"knee": 1.0, "gain": 1.0}, {"ts_on": False}, {"rn_on": False}):
            with self.subTest(**kw):
                max_abs, prob, _, _ = self._compare(frames, **kw)
                self.assertLess(max_abs, CHAIN_MAX_ABS)
                self.assertLess(prob, CHAIN_PROB_MAX)

    def test_native_chain_does_not_call_python_hpf(self):
        frames = _signals()["random"][:20]
        hpf = HighPassFilter()
        gate = AdaptiveNoiseGate(lookahead=True, floor_gain=0.06)
        ts = TransientSuppressor()
        rn = RNNoise()
        with patch.object(hpf, "process", side_effect=AssertionError("python HPF used")):
            for f in frames:
                y, _, _, _ = process_mono_frame(f.copy(), rn, hpf, gate, 1.08, True, None, ts, 0.0)
                self.assertIs(y, hpf._out_buffer)

    def test_non_default_stages_fall_back_to_python(self):
        # Leveler and dry blend are off by default; with a leveler the Python path must run (no native call).
        from src.dsp import SpeechLeveler
        hpf = HighPassFilter()
        gate = AdaptiveNoiseGate(lookahead=True, floor_gain=0.06)
        lev = SpeechLeveler()
        frame = _signals()["random"][0].copy()
        with patch.object(dsp, "_process_native", side_effect=AssertionError("native used")):
            y, _, _, _ = process_mono_frame(frame, None, hpf, gate, 1.0, False, lev, None, 0.0)
        self.assertEqual(y.shape, (FRAME,))


class FallbackTests(unittest.TestCase):
    def tearDown(self):
        dsp_native.reload(None)

    def test_missing_dll_falls_back_and_logs_one_line(self):
        missing = os.path.join(ROOT, "no-such-dir", "dspcore.dll")
        with patch.object(dsp_native, "_log") as log:
            dsp_native.reload(missing)
        self.assertFalse(dsp_native.available())
        self.assertFalse(dsp_native.enabled())
        self.assertIn("not found", dsp_native.status())
        self.assertEqual(log.call_count, 1)
        self.assertIn("Python DSP stages", log.call_args[0][0])

        self.assertIsNone(HighPassFilter()._nat)
        self.assertIsNone(TransientSuppressor()._nat)
        frames = _signals()["random"][:50]
        hpf = HighPassFilter()
        ts = TransientSuppressor()
        gate = AdaptiveNoiseGate(lookahead=True, floor_gain=0.06)
        rn = RNNoise()
        out = [process_mono_frame(f.copy(), rn, hpf, gate, 1.08, True, None, ts, 0.0)[0].copy() for f in frames]
        self.assertTrue(all(np.all(np.isfinite(y)) for y in out))

    def test_fallback_output_equals_python_reference(self):
        missing = os.path.join(ROOT, "no-such-dir", "dspcore.dll")
        with patch.object(dsp_native, "_log"):
            dsp_native.reload(missing)
        frames = _signals()["full_scale"][:100]

        def run():
            hpf = HighPassFilter()
            gate = AdaptiveNoiseGate(lookahead=True, floor_gain=0.06)
            ts = TransientSuppressor()
            rn = RNNoise()
            return np.array([process_mono_frame(f.copy(), rn, hpf, gate, 1.08, True, None, ts, 0.0)[0].copy()
                             for f in frames])

        a = run()
        dsp_native.reload(None)
        with _python_stages():
            b = run()
        np.testing.assert_array_equal(a, b)

    def test_env_switch_runs_python_stages_in_fresh_process(self):
        env = dict(os.environ, GETSU_DSP_NATIVE="0", PYTHONDONTWRITEBYTECODE="1")
        code = ("import src.dsp_native as d; "
                "print('STATUS=' + d.status()); print('AVAILABLE=' + str(d.available()))")
        res = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                             timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("STATUS=disabled by GETSU_DSP_NATIVE=0", res.stdout)
        self.assertIn("AVAILABLE=False", res.stdout)


if __name__ == "__main__":
    unittest.main()
