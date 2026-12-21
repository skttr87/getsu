import _isolation  # noqa: F401  (first: keeps this module off the real log and devices)

import itertools
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from src.win_audio import DeviceBusType, EndpointFormFactor
from src import echo_policy
from src.echo_policy import echo_wanted, read_default_output
from src.echo_ref import EchoController, EchoStage, ReferenceFeed, ReferenceRing, FRAME_SAMPLES

SPEAKER_FFS = (EndpointFormFactor.SPEAKERS, EndpointFormFactor.DIGITAL_AUDIO_DISPLAY_DEVICE)
ALL_FFS = tuple(range(0, 11))
BUSES = (DeviceBusType.BLUETOOTH_HFP, DeviceBusType.BLUETOOTH_A2DP, DeviceBusType.BLUETOOTH_LE,
         DeviceBusType.USB, DeviceBusType.INTERNAL_HD, DeviceBusType.INTEL_AUDIO, DeviceBusType.VIRTUAL,
         DeviceBusType.ROOT, DeviceBusType.UNKNOWN)
BLUETOOTH = (DeviceBusType.BLUETOOTH_HFP, DeviceBusType.BLUETOOTH_A2DP, DeviceBusType.BLUETOOTH_LE)


class SwitchRuleTable(unittest.TestCase):
    """Every form factor x bus x virtual x config value (owner decision 2026-12-21)."""

    def test_full_table(self):
        for ff, bus, virtual in itertools.product(ALL_FFS, BUSES, (False, True)):
            with self.subTest(ff=ff, bus=bus, virtual=virtual):
                on, _ = echo_wanted("auto", ff, bus, virtual)
                expected = (ff in SPEAKER_FFS) and (bus not in BLUETOOTH) and (not virtual)
                self.assertEqual(on, expected)

    def test_off_setting_wins_over_everything(self):
        for ff, bus, virtual in itertools.product(ALL_FFS + (None,), BUSES, (False, True)):
            on, reason = echo_wanted("off", ff, bus, virtual)
            self.assertFalse(on)
            self.assertEqual(reason, "off in settings")

    def test_unreadable_form_factor_is_off(self):
        on, reason = echo_wanted("auto", None, DeviceBusType.USB, False)
        self.assertFalse(on)
        self.assertIn("unreadable", reason)

    def test_speakers_on_for_each_mic_type_and_bus(self):
        # The mic does not enter the rule at all; only the output does.
        for bus in (DeviceBusType.USB, DeviceBusType.INTERNAL_HD):
            on, reason = echo_wanted("auto", EndpointFormFactor.SPEAKERS, bus, False)
            self.assertTrue(on)
            self.assertIn("speakers", reason)

    def test_monitor_speakers_on(self):
        on, _ = echo_wanted("auto", EndpointFormFactor.DIGITAL_AUDIO_DISPLAY_DEVICE, DeviceBusType.INTERNAL_HD, False)
        self.assertTrue(on)

    def test_unknown_mode_is_treated_as_auto(self):
        on, _ = echo_wanted("bogus", EndpointFormFactor.SPEAKERS, DeviceBusType.USB, False)
        self.assertTrue(on)


class ReadDefaultOutputTests(unittest.TestCase):
    def _patches(self, default, entries):
        from src import win_audio
        return (
            patch.object(win_audio, "native_get_current_default_playback", return_value=default),
            patch.object(win_audio, "native_list_active_endpoints", return_value=entries),
        )

    def test_reads_form_factor_bus_and_virtual(self):
        p1, p2 = self._patches(("{0.0.0.00000000}.{abc}", "Speakers"), [
            {"id": "{0.0.0.00000000}.{abc}", "name": "Speakers", "bus": DeviceBusType.INTERNAL_HD,
             "form_factor": EndpointFormFactor.SPEAKERS, "state": "active"},
        ])
        with p1, p2:
            out = read_default_output()
        self.assertEqual(out.form_factor, EndpointFormFactor.SPEAKERS)
        self.assertEqual(out.bus, DeviceBusType.INTERNAL_HD)
        self.assertFalse(out.virtual)

    def test_cable_is_virtual(self):
        p1, p2 = self._patches(("{0.0.0.00000000}.{cab}", "CABLE Input"), [
            {"id": "{0.0.0.00000000}.{cab}", "name": "CABLE Input (VB-Audio Virtual Cable)",
             "bus": DeviceBusType.ROOT, "form_factor": EndpointFormFactor.SPEAKERS, "state": "active"},
        ])
        with p1, p2:
            out = read_default_output()
        self.assertTrue(out.virtual)
        self.assertFalse(echo_wanted("auto", out.form_factor, out.bus, out.virtual)[0])

    def test_missing_entry_is_unreadable(self):
        p1, p2 = self._patches(("{0.0.0.00000000}.{x}", "Mystery"), [])
        with p1, p2:
            out = read_default_output()
        self.assertIsNone(out.form_factor)
        self.assertFalse(echo_wanted("auto", out.form_factor, out.bus, out.virtual)[0])


class FakeCapture:
    """Stands in for LoopbackCapture: no COM, no device."""

    instances = []

    def __init__(self, sink, endpoint_id=None, fail=False, rate=48000, channels=2):
        self.sink = sink
        self.endpoint_id = endpoint_id
        self.fail = fail
        self.rate = rate
        self.channels = channels
        self.started = 0
        self.stopped = 0
        self.alive = False
        FakeCapture.instances.append(self)

    def start(self):
        if self.fail:
            raise OSError("no loopback")
        self.started += 1
        self.alive = True
        from src.loopback import LoopbackFormat
        return LoopbackFormat(self.rate, self.channels, True, 32, 4 * self.channels)

    def is_alive(self):
        return self.alive

    def stop(self):
        self.stopped += 1
        self.alive = False
        EVENTS.append(("feed_stop", self.endpoint_id))


EVENTS = []


class FakeOutput:
    def __init__(self, ff, bus=DeviceBusType.INTERNAL_HD, virtual=False, endpoint_id="ep-default"):
        self.form_factor = ff
        self.bus = bus
        self.virtual = virtual
        self.endpoint_id = endpoint_id

    def as_dict(self):
        return {"form_factor": self.form_factor, "bus": self.bus, "virtual": self.virtual}


class ControllerDeviceChangeTests(unittest.TestCase):
    def setUp(self):
        FakeCapture.instances = []
        self.output = FakeOutput(EndpointFormFactor.SPEAKERS)
        self.ctl = EchoController("auto", feed_factory=lambda sink, ep: FakeCapture(sink, endpoint_id=ep),
                                  output_reader=lambda: self.output)

    def tearDown(self):
        self.ctl.stop()

    def test_speakers_to_headphones_to_speakers(self):
        self.assertTrue(self.ctl.refresh())
        self.assertIsNotNone(self.ctl.stage)
        self.assertTrue(self.ctl.stage.enabled)
        self.assertEqual(len(FakeCapture.instances), 1)
        self.assertEqual(FakeCapture.instances[0].started, 1)

        self.output = FakeOutput(EndpointFormFactor.HEADPHONES)
        self.assertFalse(self.ctl.refresh())
        self.assertIsNone(self.ctl.stage)  # off publishes None; the old stage is retired, not reused
        self.assertEqual(FakeCapture.instances[0].stopped, 1)

        self.output = FakeOutput(EndpointFormFactor.SPEAKERS)
        self.assertTrue(self.ctl.refresh())
        self.assertEqual(len(FakeCapture.instances), 2)
        self.assertEqual(FakeCapture.instances[1].started, 1)
        self.assertTrue(self.ctl.stage.enabled)

    def test_loopback_not_opened_when_off(self):
        self.output = FakeOutput(EndpointFormFactor.HEADSET)
        self.assertFalse(self.ctl.refresh())
        self.assertEqual(FakeCapture.instances, [])
        self.assertIsNone(self.ctl.stage)

    def test_bluetooth_speakers_off(self):
        self.output = FakeOutput(EndpointFormFactor.SPEAKERS, bus=DeviceBusType.BLUETOOTH_A2DP)
        self.assertFalse(self.ctl.refresh())
        self.assertEqual(FakeCapture.instances, [])

    def test_repeated_refresh_does_not_reopen(self):
        self.ctl.refresh()
        self.ctl.refresh()
        self.assertEqual(len(FakeCapture.instances), 1)

    def test_loopback_failure_leaves_canceller_off(self):
        ctl = EchoController("auto", feed_factory=lambda sink, ep: FakeCapture(sink, endpoint_id=ep, fail=True),
                             output_reader=lambda: self.output)
        try:
            self.assertFalse(ctl.refresh())
            self.assertEqual(ctl.reason, "loopback unavailable")
            self.assertIsNone(ctl.stage)
        finally:
            ctl.stop()

    def test_off_setting_never_opens(self):
        ctl = EchoController("off", feed_factory=lambda sink, ep: FakeCapture(sink, endpoint_id=ep), output_reader=lambda: self.output)
        self.assertFalse(ctl.refresh())
        self.assertEqual(FakeCapture.instances, [])

    def test_stop_closes_loopback_and_stage(self):
        self.ctl.refresh()
        self.ctl.stop()
        self.assertIsNone(self.ctl.stage)
        self.assertEqual(FakeCapture.instances[0].stopped, 1)
        self.assertFalse(self.ctl.on)

    def test_diagnostics_has_no_audio_and_no_name(self):
        self.ctl.refresh()
        d = self.ctl.diagnostics()
        self.assertTrue(d["on"])
        self.assertEqual(set(d["output"]), {"form_factor", "bus", "virtual"})
        self.assertNotIn("name", d["output"])
        self.assertIn("ring_underruns", d)


class FeedResampleTests(unittest.TestCase):
    def test_44k_block_is_resampled_to_48k_into_the_ring(self):
        ring = ReferenceRing()
        feed = ReferenceFeed(ring, lambda sink, ep: FakeCapture(sink, endpoint_id=ep, rate=44100, channels=1))
        feed.start()
        try:
            feed._on_block(np.full(441, 0.25, dtype=np.float32))
            # 441 samples at 44.1 kHz is 10 ms: 480 at 48 kHz, give or take the resampler's filter delay.
            self.assertGreaterEqual(ring.fill(), 470)
            self.assertLessEqual(ring.fill(), 490)
        finally:
            feed.stop()

    def test_48k_block_is_written_as_is(self):
        ring = ReferenceRing()
        feed = ReferenceFeed(ring, lambda sink, ep: FakeCapture(sink, endpoint_id=ep, rate=48000, channels=2))
        feed.start()
        try:
            feed._on_block(np.full(480, 0.5, dtype=np.float32))
            self.assertEqual(ring.fill(), 480)
        finally:
            feed.stop()


class EngineEchoWiringTests(unittest.TestCase):
    """The engine's refresh_echo / stop path, with a fake controller (no loopback, no stream)."""

    @patch("src.stream.sd.query_devices")
    def test_refresh_outside_a_running_stream_never_opens_loopback(self, mock_query):
        mock_query.return_value = {'name': 'Mock Mic', 'max_input_channels': 1, 'max_output_channels': 1}
        from src.stream import AudioEngine
        engine = AudioEngine(input_device=0, output_device=1)
        engine._echo = MagicMock()
        self.assertFalse(engine.refresh_echo())
        engine._echo.refresh.assert_not_called()
        self.assertIsNone(engine._echo_stage)

    @patch("src.stream.sd.query_devices")
    def test_refresh_publishes_stage_only_when_on(self, mock_query):
        mock_query.return_value = {'name': 'Mock Mic', 'max_input_channels': 1, 'max_output_channels': 1}
        from src.stream import AudioEngine
        engine = AudioEngine(input_device=0, output_device=1)
        stage = MagicMock()
        engine._echo = MagicMock()
        engine._echo.stage = stage
        engine._echo.refresh.return_value = True
        engine._running = True
        self.assertTrue(engine.refresh_echo())
        self.assertIs(engine._echo_stage, stage)
        engine._echo.refresh.return_value = False
        self.assertFalse(engine.refresh_echo())
        self.assertIsNone(engine._echo_stage)

    @patch("src.stream.sd.query_devices")
    def test_stop_echo_closes_controller(self, mock_query):
        mock_query.return_value = {'name': 'Mock Mic', 'max_input_channels': 1, 'max_output_channels': 1}
        from src.stream import AudioEngine
        engine = AudioEngine(input_device=0, output_device=1)
        engine._echo = MagicMock()
        engine._echo_stage = MagicMock()
        engine._stop_echo()
        engine._echo.stop.assert_called_once()
        self.assertIsNone(engine._echo_stage)


class ReopenTests(unittest.TestCase):
    """Endpoint change, dead feed, and the publish / retire order (fakes only, no COM, no device)."""

    def setUp(self):
        FakeCapture.instances = []
        del EVENTS[:]
        self.output = FakeOutput(EndpointFormFactor.SPEAKERS, endpoint_id="ep-A")
        self.published = []
        self.now = [0.0]
        self.ctl = EchoController("auto", feed_factory=lambda sink, ep: FakeCapture(sink, endpoint_id=ep),
                                  output_reader=lambda: self.output,
                                  publish=lambda stage: self.published.append(stage),
                                  clock=lambda: self.now[0])

    def tearDown(self):
        self.ctl.stop()

    def test_speakers_a_to_speakers_b_reopens_on_b_with_a_new_stage(self):
        self.assertTrue(self.ctl.refresh())
        stage_a = self.ctl.stage
        self.output = FakeOutput(EndpointFormFactor.DIGITAL_AUDIO_DISPLAY_DEVICE, endpoint_id="ep-B")
        self.assertTrue(self.ctl.refresh())
        self.assertEqual([c.endpoint_id for c in FakeCapture.instances], ["ep-A", "ep-B"])
        self.assertEqual(FakeCapture.instances[0].stopped, 1)
        self.assertTrue(FakeCapture.instances[1].alive)
        stage_b = self.ctl.stage
        self.assertIsNot(stage_a, stage_b)
        self.assertIs(self.published[-1], stage_b)
        self.assertTrue(stage_b.enabled)
        self.assertFalse(stage_a.enabled)

    def test_old_stage_is_not_closed_while_a_callback_may_hold_it(self):
        self.ctl.refresh()
        stage_a = self.ctl.stage
        self.output = FakeOutput(EndpointFormFactor.SPEAKERS, endpoint_id="ep-B")
        self.ctl.refresh()
        # Just retired: still open, a callback that read it before the publish may still be inside it.
        self.assertIsNotNone(stage_a.canceller._state)
        self.now[0] += EchoController.RETIRE_S / 2
        self.ctl.refresh()
        self.assertIsNotNone(stage_a.canceller._state)
        # After the window: closed on the next refresh, never the published stage.
        self.now[0] += EchoController.RETIRE_S
        self.ctl.refresh()
        self.assertIsNone(stage_a.canceller._state)
        self.assertIsNotNone(self.ctl.stage.canceller._state)

    def test_dead_feed_is_reopened_by_needs_refresh_and_refresh(self):
        self.ctl.refresh()
        old = self.ctl.stage
        self.assertFalse(self.ctl.needs_refresh())
        FakeCapture.instances[0].alive = False  # capture thread ended on its own (unplugged endpoint)
        self.assertTrue(self.ctl.needs_refresh())
        self.ctl.refresh()
        self.assertEqual(len(FakeCapture.instances), 2)
        self.assertEqual(FakeCapture.instances[1].endpoint_id, "ep-A")
        self.assertIsNot(self.ctl.stage, old)
        self.assertIs(self.published[-1], self.ctl.stage)
        self.assertFalse(self.ctl.needs_refresh())
        self.assertTrue(self.ctl.on)

    def test_needs_refresh_is_false_when_the_rule_is_off(self):
        self.output = FakeOutput(EndpointFormFactor.HEADPHONES, endpoint_id="ep-H")
        self.ctl.refresh()
        self.assertFalse(self.ctl.needs_refresh())
        self.assertEqual(FakeCapture.instances, [])

    def test_off_on_off_publishes_none_before_the_feed_stops(self):
        ctl = EchoController("auto", feed_factory=lambda sink, ep: FakeCapture(sink, endpoint_id=ep),
                             output_reader=lambda: self.output,
                             publish=lambda stage: EVENTS.append(("publish", None if stage is None else "stage")),
                             clock=lambda: self.now[0])
        try:
            ctl.refresh()                                     # on
            self.output = FakeOutput(EndpointFormFactor.HEADSET, endpoint_id="ep-H")
            mark = len(EVENTS)
            ctl.refresh()                                     # off
            self.assertEqual(EVENTS[mark], ("publish", None))
            stop_at = EVENTS.index(("feed_stop", "ep-A"), mark)
            self.assertLess(mark, stop_at)
            self.assertLess(EVENTS.index(("publish", None), mark), stop_at)
            self.output = FakeOutput(EndpointFormFactor.SPEAKERS, endpoint_id="ep-A")
            ctl.refresh()                                     # on again: new stage, new feed
            self.assertEqual(EVENTS[-1], ("publish", "stage"))
            self.assertEqual(len([c for c in FakeCapture.instances if c.started]), 2)
        finally:
            ctl.stop()

    def test_engine_echo_needs_refresh_reads_the_controller_flag_only(self):
        from src.stream import AudioEngine
        with patch("src.stream.sd.query_devices", return_value={
                'name': 'Mock Mic', 'max_input_channels': 1, 'max_output_channels': 1}):
            engine = AudioEngine(input_device=0, output_device=1)
        engine._echo = MagicMock()
        engine._echo.needs_refresh.return_value = True
        self.assertFalse(engine.echo_needs_refresh())   # engine not running: nothing to reopen
        engine._running = True
        self.assertTrue(engine.echo_needs_refresh())
        engine._echo.needs_refresh.assert_called()


class CallbackEchoTests(unittest.TestCase):
    """Both audio callbacks hand the 48 kHz frame to the echo stage, and only when a stage is published."""

    @patch("src.stream.sd.query_devices")
    def _engine(self, mock_query):
        mock_query.return_value = {'name': 'Mock Mic', 'max_input_channels': 1, 'max_output_channels': 1}
        from src.stream import AudioEngine
        engine = AudioEngine(input_device=0, output_device=1)
        engine.out_channels = 1
        engine.in_channels = 1
        return engine

    def test_plain_callback_calls_stage_only_when_published(self):
        engine = self._engine()
        indata = np.full((FRAME_SAMPLES, 1), 0.05, dtype=np.float32)
        outdata = np.zeros((FRAME_SAMPLES, 1), dtype=np.float32)
        stage = MagicMock()
        stage.apply.side_effect = lambda frame: frame
        engine._echo_stage = None
        engine._audio_callback(indata, outdata, FRAME_SAMPLES, None, None)
        stage.apply.assert_not_called()
        engine._echo_stage = stage
        engine._audio_callback(indata, outdata, FRAME_SAMPLES, None, None)
        stage.apply.assert_called_once()
        self.assertEqual(stage.apply.call_args.args[0].shape, (FRAME_SAMPLES,))
        self.assertEqual(engine.callback_error_count, 0)

    def test_resampled_callback_calls_stage_at_48k(self):
        engine = self._engine()
        native = 44100
        block = native // 100
        engine._setup_resampling(native, block)
        try:
            indata = np.full((block, 1), 0.05, dtype=np.float32)
            outdata = np.zeros((block, 1), dtype=np.float32)
            stage = MagicMock()
            stage.apply.side_effect = lambda frame: frame
            engine._echo_stage = stage
            engine._audio_callback_resampled(indata, outdata, block, None, None)
            stage.apply.assert_called_once()
            self.assertEqual(stage.apply.call_args.args[0].shape, (FRAME_SAMPLES,))
            self.assertEqual(engine.callback_error_count, 0)
        finally:
            engine._echo_stage = None
            engine._close_resampling()

    def test_stage_that_is_off_leaves_the_frame_unchanged(self):
        engine = self._engine()
        stage = EchoStage()
        try:
            engine._echo_stage = stage  # enabled stays False
            indata = np.full((FRAME_SAMPLES, 1), 0.05, dtype=np.float32)
            outdata = np.zeros((FRAME_SAMPLES, 1), dtype=np.float32)
            stage.canceller.process = MagicMock(side_effect=AssertionError("must not run"))
            engine._audio_callback(indata, outdata, FRAME_SAMPLES, None, None)
            stage.canceller.process.assert_not_called()
            self.assertEqual(engine.callback_error_count, 0)
        finally:
            engine._echo_stage = None
            stage.close()


class DiagnosticsEchoTests(unittest.TestCase):
    def test_echo_lines_hold_state_and_counters_only(self):
        from src import diagnostics
        status = {"mode": "auto", "on": True, "reason": "output is speakers",
                  "output": {"form_factor": 1, "bus": "HDAUDIO", "virtual": False},
                  "loopback": "LoopbackFormat(48000 Hz, 2 ch, float)", "error": None,
                  "cancelled_frames": 10, "ring_underruns": 0, "ring_recentres": 1, "ring_silent_frames": 2}
        text = "\n".join(diagnostics.echo_lines(status))
        self.assertIn("on: True", text)
        self.assertIn("reason: output is speakers", text)
        self.assertIn("form factor: 1", text)
        self.assertIn("re-centres: 1", text)
        self.assertIn("Engine not running", "\n".join(diagnostics.echo_lines(None)))


if __name__ == "__main__":
    unittest.main()
