"""
M1.6 phase 2: host buffer per direction. The Bluetooth hands-free jitter buffer stays on the microphone (input)
side; the output side (VB-CABLE) uses PortAudio's lowest setting unless the output is Bluetooth too.
"""
import unittest
from unittest.mock import patch

from src.router import DeviceBusType
from src.stream import AudioEngine, BLUETOOTH_HOST_LATENCY_S, stream_latency_setting


class TestLatencySetting(unittest.TestCase):
    def test_constant_is_the_measured_bluetooth_jitter_buffer(self):
        self.assertEqual(BLUETOOTH_HOST_LATENCY_S, 0.035)

    def test_wired_path_is_low_on_both_sides(self):
        self.assertEqual(stream_latency_setting(False, False), 'low')

    def test_bluetooth_input_only_keeps_jitter_buffer_on_input(self):
        self.assertEqual(stream_latency_setting(True, False), (0.035, 'low'))

    def test_bluetooth_output_only_is_low_on_input(self):
        self.assertEqual(stream_latency_setting(False, True), ('low', 0.035))

    def test_both_bluetooth_keeps_single_value(self):
        self.assertEqual(stream_latency_setting(True, True), 0.035)


class TestEngineOpensWithPerDirectionLatency(unittest.TestCase):
    def _start(self, input_bus, output_bus, output_bus_raises=False):
        """Starts the engine with mocked devices and returns the latency given to sd.Stream."""
        in_name, out_name = 'Mic Under Test', 'CABLE Input (Mock)'
        devices = [
            {'name': in_name, 'max_input_channels': 1, 'max_output_channels': 0, 'hostapi': 0,
             'default_samplerate': 48000.0},
            {'name': out_name, 'max_input_channels': 0, 'max_output_channels': 2, 'hostapi': 0,
             'default_samplerate': 48000.0},
        ]
        hostapis = [{'name': 'Windows WASAPI', 'default_input_device': 0, 'default_output_device': 1}]

        def bus_patch(dev, is_input=True):
            if not is_input:
                if output_bus_raises:
                    raise OSError("lookup failed")
                return output_bus if dev == out_name else DeviceBusType.UNKNOWN
            return input_bus if dev == in_name else DeviceBusType.UNKNOWN

        with patch("src.router.native_get_device_bus_type", side_effect=bus_patch), \
                patch("src.win_audio.native_get_device_bus_type", side_effect=bus_patch), \
                patch("sounddevice.query_devices",
                      side_effect=lambda i=None, *a, **k: devices if i is None else devices[i]), \
                patch("sounddevice.query_hostapis", return_value=hostapis), \
                patch("sounddevice.Stream") as mock_stream:
            engine = AudioEngine(input_device=0, output_device=1, denoise_enabled=False, high_pass_enabled=False)
            engine.start()
            engine.prepare_for_stop()
        self.assertTrue(mock_stream.called, "the engine did not open a stream")
        return mock_stream.call_args[1].get('latency')

    def test_bluetooth_mic_to_local_cable(self):
        self.assertEqual(self._start(DeviceBusType.BLUETOOTH_HFP, DeviceBusType.USB), (0.035, 'low'))

    def test_wired_mic_to_local_cable(self):
        self.assertEqual(self._start(DeviceBusType.USB, DeviceBusType.USB), 'low')

    def test_bluetooth_mic_and_bluetooth_output(self):
        self.assertEqual(self._start(DeviceBusType.BLUETOOTH_HFP, DeviceBusType.BLUETOOTH_A2DP), 0.035)

    def test_output_lookup_failure_keeps_microphone_jitter_buffer(self):
        self.assertEqual(self._start(DeviceBusType.BLUETOOTH_HFP, None, output_bus_raises=True), (0.035, 'low'))


if __name__ == "__main__":
    unittest.main()
