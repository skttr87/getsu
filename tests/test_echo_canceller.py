import _isolation  # noqa: F401  (first: keeps this module off the real log and devices)

import tracemalloc
import unittest
from unittest.mock import MagicMock

import numpy as np

from src.speexdsp import EchoCanceller
from src.echo_ref import (
    EchoStage, ReferenceRing, FRAME_SAMPLES, TARGET_FILL, MAX_FILL, RING_CAPACITY,
)

RATE = 48000


def _echo_path(rng, length=2880, delay=1440):
    """Laptop-like synthetic path: 30 ms direct delay, then decaying reverb up to 60 ms in total."""
    h = np.zeros(length, dtype=np.float64)
    h[delay] = 0.6
    taps = rng.normal(0.0, 1.0, length - delay - 1)
    decay = np.exp(-np.arange(length - delay - 1) / 400.0)
    h[delay + 1:] = 0.25 * taps * decay
    return h


def _far_end(rng, seconds):
    """Speech-like far-end signal: low-passed noise with a slow amplitude envelope, peak about 0.2."""
    n = int(RATE * seconds)
    x = rng.normal(0.0, 1.0, n)
    kernel = np.ones(12) / 12.0
    x = np.convolve(x, kernel, mode="same")
    env = 0.5 + 0.5 * np.sin(2 * np.pi * np.arange(n) / (RATE * 0.7))
    x = x * env
    return (0.2 * x / np.max(np.abs(x))).astype(np.float32)


def _erle_db(mic, out):
    return 10.0 * np.log10(np.sum(mic.astype(np.float64) ** 2) / max(np.sum(out.astype(np.float64) ** 2), 1e-20))


class EchoCancellerTests(unittest.TestCase):

    def test_erle_above_5_db_after_convergence_on_laptop_path(self):
        rng = np.random.default_rng(7)
        far = _far_end(rng, 8.0)
        h = _echo_path(rng)
        echo = np.convolve(far.astype(np.float64), h)[:len(far)].astype(np.float32)
        mic = echo.copy()  # echo only, no near-end speech
        ec = EchoCanceller(FRAME_SAMPLES, 9600, RATE)
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        try:
            outs = []
            for i in range(0, len(far) - FRAME_SAMPLES + 1, FRAME_SAMPLES):
                ec.process(mic[i:i + FRAME_SAMPLES].copy(), far[i:i + FRAME_SAMPLES].copy(), out)
                outs.append(out.copy())
            out_all = np.concatenate(outs)
            n = len(out_all)
            tail = slice(n // 2, n)  # the second half, after the filter has converged
            erle = _erle_db(mic[tail], out_all[tail])
            self.assertGreater(erle, 5.0, f"ERLE {erle:.2f} dB")
        finally:
            ec.close()

    def test_process_rejects_wrong_shapes(self):
        ec = EchoCanceller(FRAME_SAMPLES, 9600, RATE)
        try:
            good = np.zeros(FRAME_SAMPLES, dtype=np.float32)
            with self.assertRaises(ValueError):
                ec.process(np.zeros(10, dtype=np.float32), good, good)
            with self.assertRaises(ValueError):
                ec.process(good.astype(np.float64), good, good)
        finally:
            ec.close()

    def test_closed_canceller_raises(self):
        ec = EchoCanceller(FRAME_SAMPLES, 9600, RATE)
        ec.close()
        good = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        with self.assertRaises(RuntimeError):
            ec.process(good, good, good)

    def test_reset_clears_adaptation(self):
        rng = np.random.default_rng(3)
        far = _far_end(rng, 3.0)
        echo = np.convolve(far.astype(np.float64), _echo_path(rng))[:len(far)].astype(np.float32)
        ec = EchoCanceller(FRAME_SAMPLES, 9600, RATE)
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        try:
            for i in range(0, len(far), FRAME_SAMPLES):
                ec.process(echo[i:i + FRAME_SAMPLES].copy(), far[i:i + FRAME_SAMPLES].copy(), out)
            ec.reset()  # must not raise and must keep the handle usable
            ec.process(np.zeros(FRAME_SAMPLES, dtype=np.float32), np.zeros(FRAME_SAMPLES, dtype=np.float32), out)
        finally:
            ec.close()


class ReferenceRingTests(unittest.TestCase):

    def test_underrun_after_draining(self):
        ring = ReferenceRing()
        ring.write(np.full(2 * FRAME_SAMPLES, 0.3, dtype=np.float32))
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        self.assertTrue(ring.take(out))
        self.assertTrue(ring.take(out))
        self.assertFalse(ring.take(out))
        self.assertEqual(ring.underruns, 1)
        ring.write(np.full(TARGET_FILL, 0.3, dtype=np.float32))  # refill: the reader primes again and reads
        self.assertTrue(ring.take(out))

    def test_start_up_wait_is_not_an_underrun(self):
        ring = ReferenceRing()
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        ring.write(np.full(FRAME_SAMPLES, 0.3, dtype=np.float32))
        self.assertFalse(ring.take(out))
        self.assertEqual(ring.underruns, 0)

    def test_overrun_re_centres(self):
        ring = ReferenceRing()
        ring.write(np.full(MAX_FILL + 4000, 0.1, dtype=np.float32))
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        ring.take(out)
        self.assertEqual(ring.recentres, 1)
        self.assertEqual(ring.fill(), TARGET_FILL - FRAME_SAMPLES)

    def test_clock_drift_re_centres(self):
        # Writer 1 sample per 10 ms frame faster than the reader: the fill grows until the band is left.
        ring = ReferenceRing()
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        block = np.full(FRAME_SAMPLES + 1, 0.2, dtype=np.float32)
        for _ in range(3000):
            ring.write(block)
            ring.take(out)
            self.assertLessEqual(ring.fill(), MAX_FILL + FRAME_SAMPLES + 1)
        self.assertGreater(ring.recentres, 0)

    def test_wrap_around_keeps_sample_order(self):
        ring = ReferenceRing()
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        counter = 0
        last_read = None
        checked = 0
        step = 1.0 / 1e6
        for _ in range(400):  # well past the 32768-sample capacity
            block = (np.arange(counter, counter + FRAME_SAMPLES, dtype=np.float64) * step + 0.5).astype(np.float32)
            counter += FRAME_SAMPLES
            ring.write(block)
            if ring.take(out):
                if last_read is not None:
                    # consecutive frames must continue the ramp exactly across the buffer end
                    self.assertAlmostEqual(float(out[0]), float(last_read) + step, places=5)
                    checked += 1
                last_read = out[-1]
        self.assertGreater(checked, 300)

    def test_digital_silence_is_not_active(self):
        ring = ReferenceRing()
        ring.write(np.zeros(TARGET_FILL, dtype=np.float32))
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        self.assertFalse(ring.take(out))
        self.assertEqual(ring.silent_frames, 1)

    def test_take_does_not_allocate(self):
        ring = ReferenceRing()
        ring.write(np.full(RING_CAPACITY // 2, 0.1, dtype=np.float32))
        out = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        block = np.full(FRAME_SAMPLES, 0.1, dtype=np.float32)
        for _ in range(10):  # warm-up
            ring.take(out)
            ring.write(block)
        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            before = tracemalloc.get_traced_memory()[0]
            for _ in range(2000):
                ring.take(out)
                ring.write(block)
            _, peak = tracemalloc.get_traced_memory()
            after = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        self.assertLess(peak - before, 16384, f"peak growth {peak - before} bytes")
        self.assertLess(abs(after - before), 4096)


class EchoStageTests(unittest.TestCase):

    def test_silent_reference_passes_near_end_unchanged(self):
        stage = EchoStage()
        try:
            stage.enabled = True
            stage.ring.write(np.zeros(RING_CAPACITY // 4, dtype=np.float32))
            stage.canceller.process = MagicMock(side_effect=AssertionError("must not run"))
            rng = np.random.default_rng(1)
            near = (0.1 * rng.normal(size=FRAME_SAMPLES)).astype(np.float32)
            frame = near.copy()
            for _ in range(20):
                frame[:] = near
                stage.apply(frame)
                np.testing.assert_array_equal(frame, near)
            self.assertEqual(stage.cancelled_frames, 0)
        finally:
            stage.close()

    def test_disabled_stage_is_a_no_op(self):
        stage = EchoStage()
        try:
            stage.ring.write(np.full(RING_CAPACITY // 4, 0.2, dtype=np.float32))
            frame = np.full(FRAME_SAMPLES, 0.05, dtype=np.float32)
            stage.apply(frame)
            np.testing.assert_array_equal(frame, np.full(FRAME_SAMPLES, 0.05, dtype=np.float32))
            self.assertEqual(stage.cancelled_frames, 0)
        finally:
            stage.close()

    def test_enabled_stage_cancels_when_reference_active(self):
        stage = EchoStage()
        try:
            stage.enabled = True
            stage.ring.write(np.full(RING_CAPACITY // 4, 0.1, dtype=np.float32))
            frame = np.full(FRAME_SAMPLES, 0.1, dtype=np.float32)
            stage.apply(frame)
            self.assertEqual(stage.cancelled_frames, 1)
        finally:
            stage.close()


if __name__ == "__main__":
    unittest.main()
