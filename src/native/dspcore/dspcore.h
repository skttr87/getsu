/*
 * dspcore: native port of the numeric stages of src/dsp.py process_mono_frame.
 *
 * Build: opt/tools/build_dspcore.ps1 (Zig cc, x86-64 SSE2 baseline, produces src/native/dspcore.dll).
 *
 * Stages are opaque objects owned by Python (ctypes pointers). Each object keeps the state that the
 * Python class keeps (HPF: four filter values; transient suppressor: previous sample and scratch
 * buffers). Buffers are float32 arrays owned by the caller; nothing is allocated per frame except the
 * first use or a change of frame length in the transient suppressor.
 *
 * Frame-level entry points (per 10 ms frame, called from src/dsp.py):
 *   dsp_pre   : HPF -> input levels -> soft pre-clip -> clip to [-1, 1] -> optional x32767 for RNNoise
 *   dsp_post  : optional /32767 (RNNoise output) -> transient suppressor -> optional gain
 *   dsp_soft_limit : output limiter (called after the Python noise gate)
 */
#ifndef DSPCORE_H
#define DSPCORE_H

#ifdef _WIN32
#  ifdef DSPCORE_BUILD
#    define DSPCORE_API __declspec(dllexport)
#  else
#    define DSPCORE_API __declspec(dllimport)
#  endif
#else
#  define DSPCORE_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef struct dsp_hpf dsp_hpf;
typedef struct dsp_ts dsp_ts;

/* ABI version; the Python loader refuses a DLL with another value. */
#define DSPCORE_ABI_VERSION 1
DSPCORE_API int dsp_abi_version(void);

/* Biquad high-pass (Direct Form I, double state). Coefficients are the normalised b0, b1, b2, a1, a2. */
DSPCORE_API dsp_hpf *dsp_hpf_new(double b0, double b1, double b2, double a1, double a2);
DSPCORE_API void dsp_hpf_free(dsp_hpf *h);
DSPCORE_API void dsp_hpf_reset(dsp_hpf *h);
DSPCORE_API void dsp_hpf_process(dsp_hpf *h, const float *in, float *out, int n);
DSPCORE_API void dsp_hpf_get_state(const dsp_hpf *h, double *out4);

/* In-speech transient suppressor. bell is the Python table _TS_BELL (rows = window length, cols = TS_WINDOW_MAX),
 * float32, row-major, kept alive by the caller. */
DSPCORE_API dsp_ts *dsp_ts_new(float threshold_crest, double max_attenuation_db, int skip_when_no_speech,
                               const float *bell, int bell_rows, int bell_cols);
DSPCORE_API void dsp_ts_free(dsp_ts *s);
DSPCORE_API void dsp_ts_reset(dsp_ts *s);
DSPCORE_API void dsp_ts_set_prev(dsp_ts *s, double prev);
DSPCORE_API double dsp_ts_get_prev(const dsp_ts *s);
DSPCORE_API void dsp_ts_process(dsp_ts *s, float *frame, int n, double speech_prob);

/* Frame entry points. levels receives [peak (linear, before pre-clip), rms (linear, before pre-clip)].
 * scaled is written only when scale_rn is non-zero (frame * 32767, float32). */
DSPCORE_API void dsp_pre(dsp_hpf *h, const float *in, float *mono, float *scaled, int n,
                         double preclip_knee, int scale_rn, double *levels);

/* src -> dst: when unscale is non-zero, dst = src / 32767 (RNNoise output); otherwise dst = src (src may equal dst).
 * ts may be NULL. gain is applied only when it differs from 1.0. */
DSPCORE_API void dsp_post(dsp_ts *ts, const float *src, float *dst, int n, double speech_prob,
                          int unscale, double gain);

/* In-place soft limiter (tanh knee above threshold). */
DSPCORE_API void dsp_soft_limit(float *frame, int n, double threshold);

#ifdef __cplusplus
}
#endif

#endif /* DSPCORE_H */
