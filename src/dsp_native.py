"""
ctypes binding to native/dspcore.dll (M1.6 native DSP core).

The DLL holds the numeric stages of the per-frame chain (high-pass filter, input levels, soft pre-clip,
RNNoise scaling, transient suppressor, gain, output limiter). The Python stages in dsp_filters.py and
dsp_dynamics.py stay as the reference and as the fallback:

- If the DLL is missing, fails to load or has another ABI version, one line is logged and every stage
  runs in Python (same results up to float32 rounding, see tests/test_m16_native.py).
- GETSU_DSP_NATIVE=0 in the environment, or python_stages() in code, forces the Python stages. Objects
  created inside python_stages() never use the DLL.

Stage objects keep their state in the DLL (an opaque handle per object). The frame functions below take
float32 arrays by address and do not allocate.
"""
import contextlib
import ctypes
import os
import sys
from typing import Optional

import numpy as np

ABI_VERSION = 1
DLL_NAME = "dspcore.dll"

_lib = None
_status = "not loaded"
_dll_path: Optional[str] = None
_enabled = True          # switch for tests; see python_stages()

_dbl = ctypes.c_double
_int = ctypes.c_int
_vp = ctypes.c_void_p
_flt = ctypes.c_float


def _candidates():
    out = []
    if getattr(sys, "frozen", False):
        out.append(os.path.join(getattr(sys, "_MEIPASS", ""), "src", "native", DLL_NAME))
        out.append(os.path.join(os.path.dirname(sys.executable), "src", "native", DLL_NAME))
    out.append(os.path.join(os.path.dirname(__file__), "native", DLL_NAME))
    out.append(os.path.abspath(os.path.join("src", "native", DLL_NAME)))
    return out


def _log(message: str) -> None:
    try:
        from src.diagnostics import info
        info(message)
    except Exception:
        pass


def _bind(lib) -> None:
    lib.dsp_abi_version.restype = _int
    lib.dsp_abi_version.argtypes = []

    lib.dsp_hpf_new.restype = _vp
    lib.dsp_hpf_new.argtypes = [_dbl, _dbl, _dbl, _dbl, _dbl]
    lib.dsp_hpf_free.restype = None
    lib.dsp_hpf_free.argtypes = [_vp]
    lib.dsp_hpf_reset.restype = None
    lib.dsp_hpf_reset.argtypes = [_vp]
    lib.dsp_hpf_process.restype = None
    lib.dsp_hpf_process.argtypes = [_vp, _vp, _vp, _int]

    lib.dsp_ts_new.restype = _vp
    lib.dsp_ts_new.argtypes = [_flt, _dbl, _int, _vp, _int, _int]
    lib.dsp_ts_free.restype = None
    lib.dsp_ts_free.argtypes = [_vp]
    lib.dsp_ts_reset.restype = None
    lib.dsp_ts_reset.argtypes = [_vp]
    lib.dsp_ts_set_prev.restype = None
    lib.dsp_ts_set_prev.argtypes = [_vp, _dbl]
    lib.dsp_ts_get_prev.restype = _dbl
    lib.dsp_ts_get_prev.argtypes = [_vp]
    lib.dsp_ts_process.restype = None
    lib.dsp_ts_process.argtypes = [_vp, _vp, _int, _dbl]

    lib.dsp_pre.restype = None
    lib.dsp_pre.argtypes = [_vp, _vp, _vp, _vp, _int, _dbl, _int, _vp]
    lib.dsp_post.restype = None
    lib.dsp_post.argtypes = [_vp, _vp, _vp, _int, _dbl, _int, _dbl]
    lib.dsp_soft_limit.restype = None
    lib.dsp_soft_limit.argtypes = [_vp, _int, _dbl]


def _load(path_override: Optional[str] = None) -> None:
    """Load the DLL once at import. path_override lets tests point at a missing or foreign file."""
    global _lib, _status, _dll_path
    _lib = None
    _dll_path = None
    if os.environ.get("GETSU_DSP_NATIVE", "1") == "0":
        _status = "disabled by GETSU_DSP_NATIVE=0"
        return
    path = path_override
    if path is None:
        path = next((p for p in _candidates() if p and os.path.exists(p)), None)
    if not path or not os.path.exists(path):
        _status = f"{DLL_NAME} not found"
        _log(f"[DSP] native core unavailable ({_status}); using the Python DSP stages")
        return
    try:
        lib = ctypes.CDLL(path)
        _bind(lib)
        version = int(lib.dsp_abi_version())
        if version != ABI_VERSION:
            raise RuntimeError(f"ABI {version}, expected {ABI_VERSION}")
    except (OSError, AttributeError, RuntimeError) as exc:
        _status = f"load failed: {exc}"
        _log(f"[DSP] native core unavailable ({_status}); using the Python DSP stages")
        return
    _lib = lib
    _dll_path = path
    _status = f"loaded {path}"


_load()


# ----------------------------------------------------------------- switches

def available() -> bool:
    """True when the DLL is loaded (independent of the test switch)."""
    return _lib is not None


def enabled() -> bool:
    """True when new stage objects should use the DLL."""
    return _lib is not None and _enabled


def status() -> str:
    return _status


def dll_path() -> Optional[str]:
    return _dll_path


@contextlib.contextmanager
def python_stages():
    """Create stage objects inside this block to run them on the Python reference path."""
    global _enabled
    old = _enabled
    _enabled = False
    try:
        yield
    finally:
        _enabled = old


def reload(path_override: Optional[str] = None) -> None:
    """Re-run the loader (tests: a missing path forces the fallback; None searches the usual places)."""
    _load(path_override)


# ------------------------------------------------------------ stage handles

def _addr(arr: np.ndarray) -> int:
    return arr.ctypes.data


def f32c(arr: np.ndarray) -> np.ndarray:
    """float32 C-contiguous view or copy of arr (the caller writes back only when it passed a float32 array)."""
    if arr.dtype == np.float32 and arr.flags.c_contiguous:
        return arr
    return np.ascontiguousarray(arr, dtype=np.float32)


def hpf_new(b0: float, b1: float, b2: float, a1: float, a2: float):
    return _lib.dsp_hpf_new(b0, b1, b2, a1, a2)


def hpf_free(handle) -> None:
    if handle and _lib is not None:
        _lib.dsp_hpf_free(handle)


def hpf_reset(handle) -> None:
    _lib.dsp_hpf_reset(handle)


def hpf_process(handle, frame_in: np.ndarray, out: np.ndarray, n: int) -> None:
    _lib.dsp_hpf_process(handle, _addr(frame_in), _addr(out), n)


def ts_new(threshold_crest: float, max_attenuation_db: float, skip_when_no_speech: bool,
           bell: np.ndarray):
    rows, cols = bell.shape
    return _lib.dsp_ts_new(threshold_crest, max_attenuation_db, 1 if skip_when_no_speech else 0,
                           _addr(bell), rows, cols)


def ts_free(handle) -> None:
    if handle and _lib is not None:
        _lib.dsp_ts_free(handle)


def ts_reset(handle) -> None:
    _lib.dsp_ts_reset(handle)


def ts_set_prev(handle, value: float) -> None:
    _lib.dsp_ts_set_prev(handle, float(value))


def ts_get_prev(handle) -> float:
    return float(_lib.dsp_ts_get_prev(handle))


def ts_process(handle, frame: np.ndarray, n: int, speech_prob: float) -> None:
    """frame must be float32, C-contiguous, written in place."""
    _lib.dsp_ts_process(handle, _addr(frame), n, float(speech_prob))


def pre(hpf_handle, frame_in: np.ndarray, mono: np.ndarray, scaled: np.ndarray, n: int,
        preclip_knee: float, scale_rn: bool, levels: np.ndarray) -> None:
    _lib.dsp_pre(hpf_handle, _addr(frame_in), _addr(mono), _addr(scaled), n, float(preclip_knee),
                 1 if scale_rn else 0, _addr(levels))


def post(ts_handle, src: np.ndarray, dst: np.ndarray, n: int, speech_prob: float, unscale: bool,
         gain: float) -> None:
    _lib.dsp_post(ts_handle, _addr(src), _addr(dst), n, float(speech_prob), 1 if unscale else 0, float(gain))


def soft_limit_inplace(frame: np.ndarray, threshold: float) -> None:
    _lib.dsp_soft_limit(_addr(frame), frame.shape[0], float(threshold))
