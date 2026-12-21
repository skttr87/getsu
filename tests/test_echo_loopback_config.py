import _isolation  # noqa: F401  (first: keeps this module off the real log and devices)

import json
import os
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from src import config as cfgmod
from src.loopback import LoopbackFormat, parse_wave_format, to_mono_float


def _wfx(tag, channels, rate, bits, cbsize=0, extra=b""):
    block_align = channels * bits // 8
    head = struct.pack("<HHIIHHH", tag, channels, rate, rate * block_align, block_align, bits, cbsize)
    return head + extra


def _extensible(channels, rate, bits, subdata1):
    # WAVEFORMATEXTENSIBLE: wValidBits, dwChannelMask, then the subformat GUID (data1 selects PCM 1 or float 3)
    sub = struct.pack("<IHH", subdata1, 0, 0x10) + bytes([0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71])
    extra = struct.pack("<HI", bits, 0x3) + sub
    return _wfx(0xFFFE, channels, rate, bits, cbsize=22, extra=extra)


class ParseWaveFormatTests(unittest.TestCase):

    def test_plain_float_stereo(self):
        fmt = parse_wave_format(_wfx(3, 2, 48000, 32))
        self.assertEqual((fmt.rate, fmt.channels, fmt.is_float, fmt.bits, fmt.block_align),
                         (48000, 2, True, 32, 8))

    def test_extensible_float(self):
        fmt = parse_wave_format(_extensible(2, 48000, 32, 3))
        self.assertIsNotNone(fmt)
        self.assertTrue(fmt.is_float)
        self.assertEqual(fmt.channels, 2)

    def test_extensible_pcm16(self):
        fmt = parse_wave_format(_extensible(1, 44100, 16, 1))
        self.assertIsNotNone(fmt)
        self.assertFalse(fmt.is_float)
        self.assertEqual(fmt.bits, 16)
        self.assertEqual(fmt.rate, 44100)

    def test_unsupported_layouts_are_refused(self):
        self.assertIsNone(parse_wave_format(_wfx(1, 2, 48000, 24)))        # 24-bit PCM
        self.assertIsNone(parse_wave_format(_wfx(3, 2, 48000, 16)))        # float that is not 32-bit
        self.assertIsNone(parse_wave_format(_wfx(6, 2, 48000, 16)))        # A-law
        self.assertIsNone(parse_wave_format(b"\x01\x00"))                  # truncated header
        bad_align = struct.pack("<HHIIHHH", 3, 2, 48000, 384000, 4, 32, 0)  # block align does not match
        self.assertIsNone(parse_wave_format(bad_align))


class MonoConversionTests(unittest.TestCase):
    def test_float_stereo_is_averaged(self):
        fmt = LoopbackFormat(48000, 2, True, 32, 8)
        x = np.array([[0.2, 0.4], [-0.5, 0.5], [1.0, 0.0]], dtype=np.float32)
        mono = to_mono_float(x.tobytes(), 3, fmt)
        np.testing.assert_allclose(mono, [0.3, 0.0, 0.5], atol=1e-6)
        self.assertEqual(mono.dtype, np.float32)

    def test_pcm16_mono_scaled_to_unit_range(self):
        fmt = LoopbackFormat(48000, 1, False, 16, 2)
        x = np.array([0, 16384, -32768, 32767], dtype="<i2")
        mono = to_mono_float(x.tobytes(), 4, fmt)
        np.testing.assert_allclose(mono, [0.0, 0.5, -1.0, 32767 / 32768.0], atol=1e-6)

    def test_pcm32_stereo(self):
        fmt = LoopbackFormat(48000, 2, False, 32, 8)
        x = np.array([[1 << 30, 1 << 30]], dtype="<i4")
        mono = to_mono_float(x.tobytes(), 1, fmt)
        np.testing.assert_allclose(mono, [0.5], atol=1e-6)


class EchoConfigTests(unittest.TestCase):
    def _load_with(self, data):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            with patch.object(cfgmod, "CONFIG_FILE", path):
                return cfgmod.load_config()
        finally:
            os.remove(path)

    def test_default_is_auto(self):
        self.assertEqual(cfgmod.DEFAULT_CONFIG["echo_cancel"], "auto")

    def test_old_config_without_key_migrates_to_auto(self):
        cfg = self._load_with({"version": "1.4.0", "vad_threshold": 0.7})
        self.assertEqual(cfg["echo_cancel"], "auto")

    def test_explicit_off_is_kept(self):
        cfg = self._load_with({"version": "1.4.0", "echo_cancel": "off"})
        self.assertEqual(cfg["echo_cancel"], "off")

    def test_invalid_value_is_repaired(self):
        for bad in (None, 1, "on", "AUTO"):
            with self.subTest(value=bad):
                cfg = {"echo_cancel": bad, "mic_boost_db": 0, "vad_threshold": 0.7}
                self.assertTrue(cfgmod.sanitize_config(cfg))
                self.assertEqual(cfg["echo_cancel"], "auto")

    def test_valid_values_are_not_changed(self):
        for good in ("auto", "off"):
            cfg = {"echo_cancel": good, "mic_boost_db": 0, "vad_threshold": 0.7}
            cfgmod.sanitize_config(cfg)
            self.assertEqual(cfg["echo_cancel"], good)


if __name__ == "__main__":
    unittest.main()
