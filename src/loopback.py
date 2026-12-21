"""
WASAPI loopback capture of the default playback endpoint, for the echo canceller reference.

sounddevice 0.5.6 does not expose WASAPI loopback (WasapiSettings has no loopback flag), so the capture is done
here with ctypes COM, the same way src/win_audio.py talks to CoreAudio.

Read-only: the endpoint is opened in loopback mode (AUDCLNT_STREAMFLAGS_LOOPBACK), nothing is rendered and no device
or default is changed. The audio stays in memory: blocks go to the sink callback, never to disk or to a log.

Threading: start() spawns one capture thread that owns all COM objects. The sink is called from that thread with a
mono float32 block (range -1..1) at the device mix rate. The audio callback of the engine never touches this module.
"""
import ctypes
import logging
import struct
import threading
from ctypes import wintypes
from typing import Callable, Optional

import numpy as np

from src.win_audio import (
    GUID, CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator, CLSCTX_ALL, ole32,
    _safe_co_initialize,
)

logger = logging.getLogger(__name__)

IID_IAudioClient = GUID(0x1CB9AD4C, 0xDBFA, 0x4C32, (wintypes.BYTE * 8)(0xB1, 0x78, 0xC2, 0xF5, 0x68, 0xA7, 0x03, 0xB2))
IID_IAudioCaptureClient = GUID(0xC8ADBD64, 0xE71E, 0x48A0, (wintypes.BYTE * 8)(0xA4, 0xDE, 0x18, 0x5C, 0x39, 0x5C, 0xD3, 0x17))

E_RENDER = 0
E_CONSOLE = 0
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_PCM = 1
WAVE_FORMAT_IEEE_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
_FLOAT_SUBTYPE_DATA1 = 3
# Buffer of the shared loopback stream (100 ns units): 200 ms gives room for a slow poll.
BUFFER_DURATION_HNS = 2_000_000
POLL_INTERVAL_S = 0.005
START_TIMEOUT_S = 3.0

_HRESULT_OK = 0


class LoopbackFormat:
    """Mix format of the loopback stream (what Windows renders, before any conversion)."""

    def __init__(self, rate: int, channels: int, is_float: bool, bits: int, block_align: int):
        self.rate = int(rate)
        self.channels = int(channels)
        self.is_float = bool(is_float)
        self.bits = int(bits)
        self.block_align = int(block_align)

    def __repr__(self) -> str:
        kind = "float" if self.is_float else f"pcm{self.bits}"
        return f"LoopbackFormat({self.rate} Hz, {self.channels} ch, {kind})"


def parse_wave_format(fmt_bytes: bytes) -> Optional[LoopbackFormat]:
    """
    Decodes a WAVEFORMATEX (optionally WAVEFORMATEXTENSIBLE) from its raw bytes. Returns None for layouts the
    loopback path cannot read (anything other than 16/32-bit PCM or 32-bit float).
    """
    if len(fmt_bytes) < 18:
        return None
    tag, channels, rate, _avg, block_align, bits, cbsize = struct.unpack("<HHIIHHH", fmt_bytes[:18])
    is_float = False
    if tag == WAVE_FORMAT_EXTENSIBLE:
        if cbsize < 22 or len(fmt_bytes) < 40:
            return None
        sub_data1 = int(np.frombuffer(fmt_bytes[24:28], dtype="<u4")[0])
        is_float = sub_data1 == _FLOAT_SUBTYPE_DATA1
        sub_pcm = sub_data1 == WAVE_FORMAT_PCM
        if not (is_float or sub_pcm):
            return None
    elif tag == WAVE_FORMAT_IEEE_FLOAT:
        is_float = True
    elif tag != WAVE_FORMAT_PCM:
        return None
    if is_float and bits != 32:
        return None
    if not is_float and bits not in (16, 32):
        return None
    if channels < 1 or rate <= 0 or block_align != channels * bits // 8:
        return None
    return LoopbackFormat(int(rate), int(channels), is_float, int(bits), int(block_align))


def to_mono_float(raw: bytes, frames: int, fmt: LoopbackFormat) -> np.ndarray:
    """Interleaved device samples -> mono float32 in -1..1 (mean of the channels). Runs on the capture thread."""
    if fmt.is_float:
        x = np.frombuffer(raw, dtype="<f4", count=frames * fmt.channels)
    elif fmt.bits == 16:
        x = np.frombuffer(raw, dtype="<i2", count=frames * fmt.channels).astype(np.float32) * np.float32(1.0 / 32768.0)
    else:
        x = np.frombuffer(raw, dtype="<i4", count=frames * fmt.channels).astype(np.float32) * np.float32(1.0 / 2147483648.0)
    x = x.reshape(frames, fmt.channels)
    if fmt.channels == 1:
        return x[:, 0].astype(np.float32, copy=True)
    return x.mean(axis=1, dtype=np.float32)


def _vtable(obj) -> "ctypes.Array":
    return ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents, ctypes.POINTER(ctypes.c_void_p))


def _method(obj, index: int, restype, *argtypes):
    """COM method `index` of obj's vtable as a callable (obj is passed as the first argument)."""
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(_vtable(obj)[index])


def _release(ptr) -> None:
    if ptr and ptr.value:
        try:
            _method(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass
        ptr.value = None


class LoopbackCapture:
    """One loopback stream on the default playback endpoint. start() returns the mix format or raises OSError."""

    def __init__(self, sink: Callable[[np.ndarray], None], endpoint_id: Optional[str] = None):
        """endpoint_id: the exact playback endpoint to capture (IMMDeviceEnumerator::GetDevice). None means the
        default playback endpoint at the time of start()."""
        self._sink = sink
        self._endpoint_id = endpoint_id
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._alive = False
        self._error: Optional[str] = None
        self.format: Optional[LoopbackFormat] = None
        self.packets = 0
        self.silent_packets = 0

    def is_alive(self) -> bool:
        """True while the capture thread is pumping. False after stop, or after the thread ended on its own
        (endpoint unplugged, COM error), so the owner can reopen it."""
        return self._alive

    def start(self) -> LoopbackFormat:
        if self._thread is not None:
            raise RuntimeError("loopback capture already started")
        self._thread = threading.Thread(target=self._run, name="getsu-loopback", daemon=True)
        self._thread.start()
        if not self._ready.wait(START_TIMEOUT_S) or self._error or self.format is None:
            self._stop.set()
            raise OSError(self._error or "loopback did not start in time")
        return self.format

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None

    def _fail(self, text: str) -> None:
        self._error = text
        self._ready.set()

    def _run(self) -> None:
        enumerator = ctypes.c_void_p()
        device = ctypes.c_void_p()
        client = ctypes.c_void_p()
        capture = ctypes.c_void_p()
        wfx_ptr = ctypes.c_void_p()
        started = False
        try:
            _safe_co_initialize()
            if ole32 is None:
                return self._fail("COM is not available")
            hr = ole32.CoCreateInstance(ctypes.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                                        ctypes.byref(IID_IMMDeviceEnumerator), ctypes.byref(enumerator))
            if hr != _HRESULT_OK or not enumerator:
                return self._fail(f"CoCreateInstance failed ({hr:#x})")
            if self._endpoint_id:
                # IMMDeviceEnumerator::GetDevice (vtable index 5): the endpoint the caller read, not whatever the
                # default is when this thread runs.
                get_device = _method(enumerator, 5, ctypes.c_int, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p))
                if get_device(enumerator, self._endpoint_id, ctypes.byref(device)) != _HRESULT_OK or not device:
                    return self._fail("playback endpoint not found")
            else:
                get_default = _method(enumerator, 4, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(ctypes.c_void_p))
                if get_default(enumerator, E_RENDER, E_CONSOLE, ctypes.byref(device)) != _HRESULT_OK or not device:
                    return self._fail("no default playback endpoint")
            activate = _method(device, 3, ctypes.c_int, ctypes.POINTER(GUID), ctypes.c_uint32, ctypes.c_void_p,
                               ctypes.POINTER(ctypes.c_void_p))
            if activate(device, ctypes.byref(IID_IAudioClient), CLSCTX_ALL, None, ctypes.byref(client)) != _HRESULT_OK:
                return self._fail("IAudioClient activation failed")
            get_mix = _method(client, 8, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
            if get_mix(client, ctypes.byref(wfx_ptr)) != _HRESULT_OK or not wfx_ptr:
                return self._fail("GetMixFormat failed")
            # Read the 18-byte WAVEFORMATEX header first, then exactly cbSize extra bytes (never past the structure).
            head = ctypes.string_at(wfx_ptr.value, 18)
            cbsize = struct.unpack("<H", head[16:18])[0]
            fmt_bytes = head + (ctypes.string_at(wfx_ptr.value + 18, cbsize) if cbsize else b"")
            fmt = parse_wave_format(fmt_bytes)
            if fmt is None:
                return self._fail("unsupported loopback mix format")
            initialize = _method(client, 3, ctypes.c_int, ctypes.c_int, ctypes.c_uint32, ctypes.c_int64,
                                 ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p)
            hr = initialize(client, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK,
                            BUFFER_DURATION_HNS, 0, wfx_ptr, None)
            if hr != _HRESULT_OK:
                return self._fail(f"loopback Initialize failed ({hr & 0xFFFFFFFF:#x})")
            get_service = _method(client, 14, ctypes.c_int, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
            if get_service(client, ctypes.byref(IID_IAudioCaptureClient), ctypes.byref(capture)) != _HRESULT_OK:
                return self._fail("capture service not available")
            self.format = fmt
            start = _method(client, 10, ctypes.c_int)
            if start(client) != _HRESULT_OK:
                return self._fail("loopback Start failed")
            started = True
            self._alive = True
            self._ready.set()
            self._pump(capture, fmt)
        except Exception as e:  # never raise into the caller's thread: report through start()
            logger.debug("loopback capture stopped: %s", e)
            if not self._ready.is_set():
                self._fail(f"loopback error: {e}")
        finally:
            self._alive = False
            if started and client:
                try:
                    _method(client, 11, ctypes.c_int)(client)
                except Exception:
                    pass
            _release(capture)
            _release(client)
            _release(device)
            _release(enumerator)
            if wfx_ptr and ole32 is not None and hasattr(ole32, "CoTaskMemFree"):
                try:
                    ole32.CoTaskMemFree(wfx_ptr)
                except Exception:
                    pass

    def _pump(self, capture, fmt: LoopbackFormat) -> None:
        next_size = _method(capture, 5, ctypes.c_int, ctypes.POINTER(ctypes.c_uint32))
        get_buffer = _method(capture, 3, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
                             ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p, ctypes.c_void_p)
        release_buffer = _method(capture, 4, ctypes.c_int, ctypes.c_uint32)
        size = ctypes.c_uint32(0)
        frames = ctypes.c_uint32(0)
        flags = ctypes.c_uint32(0)
        data = ctypes.c_void_p()
        while not self._stop.is_set():
            self._stop.wait(POLL_INTERVAL_S)
            if self._stop.is_set():
                break
            if next_size(capture, ctypes.byref(size)) != _HRESULT_OK:
                break
            while size.value > 0 and not self._stop.is_set():
                if get_buffer(capture, ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags),
                              None, None) != _HRESULT_OK:
                    return
                n = int(frames.value)
                self.packets += 1
                if flags.value & AUDCLNT_BUFFERFLAGS_SILENT or not data.value or n == 0:
                    self.silent_packets += 1
                    block = np.zeros(n, dtype=np.float32)
                else:
                    raw = ctypes.string_at(data.value, n * fmt.block_align)
                    block = to_mono_float(raw, n, fmt)
                release_buffer(capture, frames)
                if n:
                    self._sink(block)
                if next_size(capture, ctypes.byref(size)) != _HRESULT_OK:
                    return
