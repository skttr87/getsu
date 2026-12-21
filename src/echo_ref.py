"""
Echo cancellation for the live engine: reference ring, per-stream stage and the controller that owns them.

Data path (48 kHz mono, float32 on the pipeline scale):
  loopback thread (src/loopback.py) -> ReferenceFeed (resample to 48 kHz if needed) -> ReferenceRing (SPSC)
  audio callback -> EchoStage.apply(frame): take 480 reference samples, EchoCanceller.process(frame, ref) in place.

Latency reasoning. Let D be the echo path delay of the speakers: output buffer + acoustic path + input buffer, so
the echo in the microphone at time t is the loopback sample captured at t - D. The reader hands the canceller the
oldest samples in the ring, which were captured F / 48000 s before the newest one, where F is the fill (TARGET_FILL
in steady state, 15 ms). The canceller then sees the echo at a delay of D - F / 48000 s, and mdf models delays from
0 to 200 ms. So the fill must stay below D: a 30 ms lag would be wrong for short paths (D around 20-30 ms for a
desk speaker with low-latency buffers), while 15 ms keeps D - lag at 5-45 ms for those paths and well inside the
tail. Speakers are the only output class the rule turns the canceller on for; Bluetooth speakers (150-300 ms) are
excluded by the rule.

Ring discipline. The writer (loopback thread) owns _w, the reader (audio callback) owns _r; both only increase, so
no lock is needed. Fill = _w - _r. Below FRAME_SAMPLES the reader has no frame (underrun; the stage waits until
TARGET_FILL is in the ring again and passes the frame through). Above MAX_FILL the reader re-centres to TARGET_FILL
(overrun, or clock drift between the playback and the capture clocks). Each event is counted.

Callback rules (rules.md section 4): ReferenceRing.take and EchoStage.apply allocate nothing, take no locks, log
nothing and make no COM calls. Start, stop and refresh run on worker threads (EchoController).

Privacy: the reference audio stays in memory. It is never written to disk, logged or put in diagnostics. Only state
changes (on or off with the reason, output type, loopback format) are logged.
"""
import logging
import threading
from typing import Callable, Dict, Optional

import numpy as np

from src.speexdsp import EchoCanceller, Resampler
from src.echo_policy import (
    ECHO_CANCEL_AUTO, ECHO_CANCEL_MODES, echo_wanted, read_default_output,
)

logger = logging.getLogger(__name__)

ENGINE_RATE = 48000
FRAME_SAMPLES = 480                 # 10 ms at 48 kHz, the engine frame
RING_CAPACITY = 32768               # 0.68 s, the lab's reference ring size
TARGET_FILL = 720                   # 15 ms: the reader's steady fill (reference lag, see the latency note above)
MAX_FILL = 1920                     # 40 ms: above this the reader re-centres
SILENCE_EPS = 1e-6                  # a reference frame below this peak is digital silence (canceller skipped)


class ReferenceRing:
    """Single-producer / single-consumer ring of float32 samples. Preallocated; writer and reader indices only grow."""

    def __init__(self, capacity: int = RING_CAPACITY, frame: int = FRAME_SAMPLES,
                 target: int = TARGET_FILL, max_fill: int = MAX_FILL):
        if capacity <= max_fill + frame or target < frame or max_fill < target:
            raise ValueError("ring band must satisfy frame <= target <= max_fill < capacity - frame")
        self._buf = np.zeros(capacity, dtype=np.float32)
        self._cap = int(capacity)
        self._frame = int(frame)
        self._target = int(target)
        self._max_fill = int(max_fill)
        self._w = 0
        self._r = 0
        self._primed = False
        self._abs = np.zeros(frame, dtype=np.float32)
        self.underruns = 0
        self.recentres = 0
        self.silent_frames = 0
        self.last_frame_active = False

    def reset(self) -> None:
        """Empties the ring. Call only while nothing writes or reads (stage disabled, feed stopped)."""
        self._w = 0
        self._r = 0
        self._primed = False
        self._buf[:] = 0.0

    def fill(self) -> int:
        return self._w - self._r

    def write(self, x: np.ndarray) -> None:
        """Writer side (loopback thread). x is a 1-D float32 block; it is copied into the ring."""
        n = int(x.shape[0])
        if n == 0:
            return
        if n > self._cap:
            x = x[-self._cap:]
            n = self._cap
        pos = self._w % self._cap
        first = min(n, self._cap - pos)
        self._buf[pos:pos + first] = x[:first]
        if n > first:
            self._buf[:n - first] = x[first:]
        self._w += n

    def take(self, out: np.ndarray) -> bool:
        """
        Reader side (audio callback). Copies the next frame into out (float32, length FRAME_SAMPLES).
        Returns True when out holds a reference frame with signal in it; False for an underrun, the start-up
        wait and digital silence (the caller then passes the microphone frame through unchanged).
        """
        fill = self._w - self._r
        if fill > self._max_fill:
            self._r = self._w - self._target
            self.recentres += 1
            fill = self._target
        if not self._primed:
            if fill < self._target:
                self.last_frame_active = False
                return False
            self._primed = True
        if fill < self._frame:
            self._primed = False
            self.underruns += 1
            self.last_frame_active = False
            return False
        n = self._frame
        pos = self._r % self._cap
        first = min(n, self._cap - pos)
        out[:first] = self._buf[pos:pos + first]
        if n > first:
            out[first:] = self._buf[:n - first]
        self._r += n
        np.abs(out, out=self._abs)
        active = bool(self._abs.max() > SILENCE_EPS)
        if not active:
            self.silent_frames += 1
        self.last_frame_active = active
        return active


class EchoStage:
    """Canceller and reference ring of one engine. Created by EchoController; enabled and disabled from workers."""

    def __init__(self, canceller: Optional[EchoCanceller] = None, ring: Optional[ReferenceRing] = None):
        self.canceller = canceller if canceller is not None else EchoCanceller(FRAME_SAMPLES, 9600, ENGINE_RATE)
        self.ring = ring if ring is not None else ReferenceRing()
        self.enabled = False
        self.cancelled_frames = 0
        self._ref = np.zeros(FRAME_SAMPLES, dtype=np.float32)
        self._out = np.zeros(FRAME_SAMPLES, dtype=np.float32)

    def apply(self, frame: np.ndarray) -> np.ndarray:
        """Audio callback. Cancels the echo in frame (float32, length FRAME_SAMPLES) in place when enabled."""
        if not self.enabled:
            return frame
        if not self.ring.take(self._ref):
            return frame
        self.canceller.process(frame, self._ref, self._out)
        np.copyto(frame, self._out)
        self.cancelled_frames += 1
        return frame

    def close(self) -> None:
        self.enabled = False
        self.canceller.close()


class ReferenceFeed:
    """Loopback capture into a ReferenceRing, with a resampler when the device mix rate is not 48 kHz."""

    def __init__(self, ring: ReferenceRing, capture_factory: Optional[Callable[[Callable], object]] = None):
        self._ring = ring
        self._factory = capture_factory
        self._capture = None
        self._resampler: Optional[Resampler] = None
        self.rate: Optional[int] = None
        self.channels: Optional[int] = None
        self.blocks = 0

    def start(self) -> str:
        """Opens the loopback. Returns the mix format text for the log. Raises OSError when it cannot open."""
        if self._capture is not None:
            raise RuntimeError("feed already running")
        if self._factory is None:
            from src.loopback import LoopbackCapture
            capture = LoopbackCapture(self._on_block)
        else:
            capture = self._factory(self._on_block)
        fmt = capture.start()
        self._capture = capture
        self.rate = int(fmt.rate)
        self.channels = int(fmt.channels)
        if self.rate != ENGINE_RATE:
            # Blocks are at most 100 ms long in practice; the resampler is sized for that once, here.
            self._resampler = Resampler(self.rate, ENGINE_RATE, channels=1, max_block_in=self.rate // 10)
        return repr(fmt)

    def _on_block(self, mono: np.ndarray) -> None:
        """Loopback thread. Resampling and the ring write only; the audio callback is not involved."""
        self.blocks += 1
        rs = self._resampler
        if rs is None:
            self._ring.write(mono)
        else:
            self._ring.write(np.array(rs.process(np.ascontiguousarray(mono)), dtype=np.float32, copy=True))

    def stop(self) -> None:
        capture = self._capture
        self._capture = None
        if capture is not None:
            try:
                capture.stop()
            except Exception:
                pass
        rs = self._resampler
        self._resampler = None
        if rs is not None:
            rs.close()

    @property
    def running(self) -> bool:
        return self._capture is not None


class EchoController:
    """
    Owns the loopback feed, the ring and the canceller of one AudioEngine. refresh() applies the switch rule and
    opens or closes the loopback. It runs on the engine's start path and on the watchdog's default-change poll,
    never in the audio callback.
    """

    def __init__(self, mode: str = ECHO_CANCEL_AUTO, feed_factory: Optional[Callable] = None,
                 output_reader: Optional[Callable] = None):
        self.mode = mode if mode in ECHO_CANCEL_MODES else ECHO_CANCEL_AUTO
        self._feed_factory = feed_factory
        self._output_reader = output_reader or read_default_output
        self._lock = threading.Lock()
        self.stage: Optional[EchoStage] = None
        self._feed: Optional[ReferenceFeed] = None
        self.on = False
        self.reason = "not evaluated"
        self.output: Dict = {}
        self.loopback_format: Optional[str] = None
        self.last_error: Optional[str] = None

    def refresh(self) -> bool:
        """Applies the switch rule to the current default output. Returns True when the canceller is on."""
        with self._lock:
            try:
                out = self._output_reader()
                form_factor, bus, virtual = out.form_factor, out.bus, out.virtual
                self.output = out.as_dict()
            except Exception as e:
                form_factor, bus, virtual = None, None, False
                self.output = {}
                self.last_error = f"output read failed: {type(e).__name__}"
            want, reason = echo_wanted(self.mode, form_factor, bus, virtual)
            if want:
                want, reason = self._ensure_running(reason)
            else:
                self._stop_running()
            self._set_state(want, reason)
            return self.on

    def _ensure_running(self, reason: str):
        if self.stage is None:
            try:
                self.stage = EchoStage()
            except Exception as e:
                self.last_error = f"canceller init failed: {type(e).__name__}"
                return False, "canceller unavailable"
        if self._feed is not None and self._feed.running:
            return True, reason
        stage = self.stage
        stage.enabled = False
        stage.ring.reset()
        stage.canceller.reset()
        feed = ReferenceFeed(stage.ring, self._feed_factory)
        try:
            self.loopback_format = feed.start()
        except Exception as e:
            self.last_error = f"loopback unavailable: {type(e).__name__}"
            self.loopback_format = None
            return False, "loopback unavailable"
        self._feed = feed
        self.last_error = None
        stage.enabled = True
        return True, reason

    def _stop_running(self) -> None:
        if self.stage is not None:
            self.stage.enabled = False
        feed = self._feed
        self._feed = None
        if feed is not None:
            feed.stop()

    def _set_state(self, on: bool, reason: str) -> None:
        if on != self.on or reason != self.reason:
            self.on = on
            self.reason = reason
            state = "on" if on else "off"
            try:
                from src.diagnostics import info as log_info
                fmt = f" loopback {self.loopback_format}" if (on and self.loopback_format) else ""
                log_info(f"[ECHO] Echo cancellation {state}: {reason}; output {self.output}{fmt}")
            except Exception:
                pass
        else:
            self.on = on

    def stop(self) -> None:
        """Closes the loopback and frees the canceller. Call only after the audio stream has stopped."""
        with self._lock:
            self._stop_running()
            stage = self.stage
            self.stage = None
            if stage is not None:
                stage.close()
            self._set_state(False, "stopped")

    def diagnostics(self) -> Dict:
        """Echo state for the diagnostics report. Counters and types only, never audio."""
        stage = self.stage
        ring = stage.ring if stage is not None else None
        return {
            "mode": self.mode,
            "on": self.on,
            "reason": self.reason,
            "output": dict(self.output),
            "loopback": self.loopback_format,
            "error": self.last_error,
            "cancelled_frames": stage.cancelled_frames if stage is not None else 0,
            "ring_underruns": ring.underruns if ring is not None else 0,
            "ring_recentres": ring.recentres if ring is not None else 0,
            "ring_silent_frames": ring.silent_frames if ring is not None else 0,
        }
