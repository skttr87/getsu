"""
Guards that fail the run when a test touched the owner's machine: the real getsu.log, the real PortAudio stack or
the real COM device enumerator. Named test_zz_* so it runs after the other modules.
"""
import os
import unittest

import _isolation

import sounddevice as sd

import src.diagnostics as diag
import src.win_audio as win_audio


class TestLogIsolation(unittest.TestCase):
    def test_appdata_points_at_the_temp_directory(self):
        self.assertEqual(os.path.normcase(os.environ["APPDATA"]), os.path.normcase(_isolation.TEMP_APPDATA))

    def test_shared_log_file_is_under_the_temp_directory(self):
        diag.get_file_handler()
        path = os.path.normcase(os.path.abspath(diag.log_path()))
        self.assertTrue(path.startswith(os.path.normcase(os.path.abspath(_isolation.TEMP_DIR))), path)
        handler = diag.get_file_handler()
        if handler is not None:
            self.assertTrue(os.path.normcase(handler.baseFilename).startswith(
                os.path.normcase(os.path.abspath(_isolation.TEMP_DIR))), handler.baseFilename)

    def test_real_log_file_was_not_written_during_the_run(self):
        before = _isolation.REAL_LOG_SIZE_BEFORE
        now = os.path.getsize(_isolation.REAL_LOG_PATH) if os.path.exists(_isolation.REAL_LOG_PATH) else None
        self.assertEqual(now, before, f"the tests wrote to {_isolation.REAL_LOG_PATH}")


class _RefusalTestCase(unittest.TestCase):
    """The refusal tests below call the stand-ins on purpose; their entries are removed so the final check sees only accidents."""

    def expect_refused(self, call):
        before = len(_isolation.REFUSED)
        with self.assertRaises(_isolation.RealCallRefused):
            call()
        del _isolation.REFUSED[before:]


class TestPortAudioAndComIsolation(_RefusalTestCase):
    def test_real_query_devices_is_refused(self):
        self.expect_refused(sd.query_devices)

    def test_real_query_hostapis_is_refused(self):
        self.expect_refused(sd.query_hostapis)

    def test_real_stream_is_refused(self):
        self.expect_refused(lambda: sd.InputStream(samplerate=48000))

    def test_com_is_refused(self):
        self.expect_refused(lambda: win_audio.ole32.CoCreateInstance(None, None, 1, None, None))


class TestZNoStreamWasAttempted(unittest.TestCase):
    """Runs last in this module (name sorts after the other classes). A refused call means a test reached a real
    PortAudio or COM entry point without patching it. Production code catches most of those refusals, so only
    opening or playing a stream fails here. _isolation.REFUSED holds every refused name for a closer look."""

    def test_no_test_tried_to_open_or_play_a_stream(self):
        attempts = [name for name in _isolation.REFUSED
                    if name.startswith("sounddevice.") and name.split(".", 1)[1] in _isolation.STREAM_ENTRY_POINTS]
        self.assertEqual(attempts, [], "a test tried to open or play an audio stream")


if __name__ == "__main__":
    unittest.main()
