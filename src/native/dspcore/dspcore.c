/*
 * dspcore: numeric stages of the Getsu per-frame DSP chain (see dspcore.h).
 *
 * Each function mirrors the Python stage it replaces, in the same order of operations and the same
 * float32 / float64 types: the HPF runs in float64 state like the Python loop path, the transient
 * suppressor and the limiter work in float32 like the numpy code. Compile without fast-math and with
 * FP contraction off, so that no multiply-add is fused.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "dspcore.h"

#pragma STDC FP_CONTRACT OFF

#define DSPCORE_HPF_FLUSH 1e-15         /* anti-denormal threshold, as in dsp_filters.py */
#define DSPCORE_TS_RADIUS 24            /* 0.5 ms each side at 48 kHz, as in dsp_dynamics.py */
#define DSPCORE_TS_SKIP_PROB 0.20       /* TS_SKIP_SPEECH_PROB */
#define DSPCORE_TS_MIN_RMS 1e-4         /* below this the frame is passed through */
#define DSPCORE_TS_EPS 1e-6             /* added to the frame rms before the crest division */
#define DSPCORE_TS_BELL_COLS 49         /* TS_WINDOW_MAX */
#define DSPCORE_RN_SCALE 32767.0f       /* RNNoise input / output scale (int16 range) */

struct dsp_hpf {
    double b0, b1, b2, a1, a2;
    double x1, x2, y1, y2;
};

struct dsp_ts {
    float threshold_crest;
    double max_att_db;
    int skip;
    double prev;                        /* previous sample; always an exact float32 value */
    const float *bell;
    int bell_rows;
    int bell_cols;
    float *diff;
    float *crest;
    float *gain;
    int cap;
};

DSPCORE_API int dsp_abi_version(void)
{
    return DSPCORE_ABI_VERSION;
}

/* ------------------------------------------------------------------ HPF */

DSPCORE_API dsp_hpf *dsp_hpf_new(double b0, double b1, double b2, double a1, double a2)
{
    dsp_hpf *h = (dsp_hpf *)calloc(1, sizeof(dsp_hpf));
    if (!h) return NULL;
    h->b0 = b0;
    h->b1 = b1;
    h->b2 = b2;
    h->a1 = a1;
    h->a2 = a2;
    return h;
}

DSPCORE_API void dsp_hpf_free(dsp_hpf *h)
{
    free(h);
}

DSPCORE_API void dsp_hpf_reset(dsp_hpf *h)
{
    if (!h) return;
    h->x1 = h->x2 = h->y1 = h->y2 = 0.0;
}

DSPCORE_API void dsp_hpf_get_state(const dsp_hpf *h, double *out4)
{
    out4[0] = h->x1;
    out4[1] = h->x2;
    out4[2] = h->y1;
    out4[3] = h->y2;
}

/* Same expression and order as _process_loop in dsp_filters.py. */
static void hpf_run(dsp_hpf *h, const float *in, float *out, int n)
{
    const double b0 = h->b0, b1 = h->b1, b2 = h->b2, a1 = h->a1, a2 = h->a2;
    double x1 = h->x1, x2 = h->x2, y1 = h->y1, y2 = h->y2;
    int i;
    for (i = 0; i < n; i++) {
        double x0 = (double)in[i];
        double y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
        if (-DSPCORE_HPF_FLUSH < y0 && y0 < DSPCORE_HPF_FLUSH) y0 = 0.0;
        out[i] = (float)y0;
        x2 = x1;
        x1 = x0;
        y2 = y1;
        y1 = y0;
    }
    h->x1 = x1;
    h->x2 = x2;
    h->y1 = y1;
    h->y2 = y2;
}

DSPCORE_API void dsp_hpf_process(dsp_hpf *h, const float *in, float *out, int n)
{
    if (!h || n <= 0) return;
    hpf_run(h, in, out, n);
}

/* ------------------------------------------------------- transient suppressor */

DSPCORE_API dsp_ts *dsp_ts_new(float threshold_crest, double max_attenuation_db, int skip_when_no_speech,
                               const float *bell, int bell_rows, int bell_cols)
{
    dsp_ts *s = (dsp_ts *)calloc(1, sizeof(dsp_ts));
    if (!s) return NULL;
    s->threshold_crest = threshold_crest;
    s->max_att_db = max_attenuation_db;
    s->skip = skip_when_no_speech ? 1 : 0;
    s->bell = bell;
    s->bell_rows = bell_rows;
    s->bell_cols = bell_cols;
    return s;
}

DSPCORE_API void dsp_ts_free(dsp_ts *s)
{
    if (!s) return;
    free(s->diff);
    free(s->crest);
    free(s->gain);
    free(s);
}

DSPCORE_API void dsp_ts_reset(dsp_ts *s)
{
    if (s) s->prev = 0.0;
}

DSPCORE_API void dsp_ts_set_prev(dsp_ts *s, double prev)
{
    if (s) s->prev = prev;
}

DSPCORE_API double dsp_ts_get_prev(const dsp_ts *s)
{
    return s ? s->prev : 0.0;
}

/* Scratch buffers are allocated on the first call and when the frame length changes. */
static int ts_ensure(dsp_ts *s, int n)
{
    if (n <= s->cap) return 1;
    free(s->diff);
    free(s->crest);
    free(s->gain);
    s->diff = (float *)calloc((size_t)n, sizeof(float));
    s->crest = (float *)calloc((size_t)n, sizeof(float));
    s->gain = (float *)calloc((size_t)n, sizeof(float));
    if (!s->diff || !s->crest || !s->gain) {
        free(s->diff);
        free(s->crest);
        free(s->gain);
        s->diff = s->crest = s->gain = NULL;
        s->cap = 0;
        return 0;
    }
    s->cap = n;
    return 1;
}

DSPCORE_API void dsp_ts_process(dsp_ts *s, float *frame, int n, double speech_prob)
{
    float *diff, *crest, *gain;
    double acc = 0.0;
    float rms_diff, rd, thr;
    int i, k, n_spk = 0;

    if (!s || n <= 0) return;
    if (s->skip && speech_prob < DSPCORE_TS_SKIP_PROB) {
        s->prev = (double)frame[n - 1];
        return;
    }
    if (!ts_ensure(s, n)) return;

    diff = s->diff;
    crest = s->crest;
    gain = s->gain;

    /* High-frequency first difference, carrying the previous sample across frames. */
    diff[0] = frame[0] - (float)s->prev;
    for (i = 1; i < n; i++) diff[i] = frame[i] - frame[i - 1];
    s->prev = (double)frame[n - 1];

    for (i = 0; i < n; i++) {
        float sq = diff[i] * diff[i];
        acc += (double)sq;
    }
    rms_diff = sqrtf((float)(acc / (double)n));
    if ((double)rms_diff < DSPCORE_TS_MIN_RMS) return;

    rd = (float)((double)rms_diff + DSPCORE_TS_EPS);
    for (i = 0; i < n; i++) crest[i] = fabsf(diff[i]) / rd;

    thr = s->threshold_crest;
    for (i = 0; i < n; i++) {
        if (crest[i] >= thr) n_spk++;
    }
    if (n_spk == 0) return;

    for (i = 0; i < n; i++) gain[i] = 1.0f;
    for (i = 0; i < n; i++) {
        double peak, att, spike_gain, om;
        int st, en, len;
        const float *row;
        if (!(crest[i] >= thr)) continue;
        peak = (double)crest[i];
        att = 6.0 + (peak - (double)s->threshold_crest) * 0.8;
        if (att > s->max_att_db) att = s->max_att_db;
        spike_gain = pow(10.0, -att / 20.0);
        st = i - DSPCORE_TS_RADIUS;
        if (st < 0) st = 0;
        en = i + DSPCORE_TS_RADIUS + 1;
        if (en > n) en = n;
        len = en - st;
        if (len <= 0 || len >= s->bell_rows || s->bell_cols < len) continue;
        row = s->bell + (size_t)len * (size_t)s->bell_cols;
        om = 1.0 - spike_gain;
        for (k = 0; k < len; k++) {
            float v = (float)(1.0 - om * (double)row[k]);
            if (v < gain[st + k]) gain[st + k] = v;
        }
    }
    for (i = 0; i < n; i++) frame[i] = frame[i] * gain[i];
}

/* ------------------------------------------------------------ frame entry points */

DSPCORE_API void dsp_pre(dsp_hpf *h, const float *in, float *mono, float *scaled, int n,
                         double preclip_knee, int scale_rn, double *levels)
{
    float mx, mn;
    double sq = 0.0, peak, neg_min;
    int i;

    hpf_run(h, in, mono, n);

    /* calculate_levels: peak and rms of the high-passed signal, before the pre-clip. */
    mx = mono[0];
    mn = mono[0];
    for (i = 0; i < n; i++) {
        float x = mono[i];
        double xd = (double)x;
        if (x > mx) mx = x;
        if (x < mn) mn = x;
        sq += xd * xd;
    }
    peak = (double)mx;
    neg_min = -(double)mn;
    if (neg_min > peak) peak = neg_min;
    levels[0] = peak;
    levels[1] = sqrt(sq / (double)n);

    /* soft_preclip (tanh knee above preclip_knee); a knee of 1.0 or more disables it. */
    if (preclip_knee < 1.0) {
        float kf = (float)preclip_knee;
        float sc = (float)(1.0 - preclip_knee);
        for (i = 0; i < n; i++) {
            float x = mono[i];
            float ax = fabsf(x);
            if (ax > kf) {
                float ex = ax - kf;
                float t = tanhf(ex / sc);
                float y = kf + sc * t;
                mono[i] = (x < 0.0f) ? -y : y;
            }
        }
    }

    /* np.clip(frame, -1, 1, out=frame) */
    for (i = 0; i < n; i++) {
        if (mono[i] > 1.0f) mono[i] = 1.0f;
        else if (mono[i] < -1.0f) mono[i] = -1.0f;
    }

    if (scale_rn) {
        for (i = 0; i < n; i++) scaled[i] = mono[i] * DSPCORE_RN_SCALE;
    }
}

DSPCORE_API void dsp_post(dsp_ts *ts, const float *src, float *dst, int n, double speech_prob,
                          int unscale, double gain)
{
    int i;
    if (n <= 0) return;
    if (unscale) {
        for (i = 0; i < n; i++) dst[i] = src[i] / DSPCORE_RN_SCALE;
    } else if (src != dst) {
        memcpy(dst, src, (size_t)n * sizeof(float));
    }
    if (ts) dsp_ts_process(ts, dst, n, speech_prob);
    if (gain != 1.0) {
        float g = (float)gain;
        for (i = 0; i < n; i++) dst[i] = dst[i] * g;
    }
}

DSPCORE_API void dsp_soft_limit(float *frame, int n, double threshold)
{
    float th = (float)threshold;
    float sc = (float)(1.0 - threshold);
    int i;
    for (i = 0; i < n; i++) {
        float x = frame[i];
        float ax = fabsf(x);
        if (ax > th) {
            float t = tanhf((ax - th) / sc);
            float y = th + sc * t;
            frame[i] = (x < 0.0f) ? -y : y;
        }
    }
}
