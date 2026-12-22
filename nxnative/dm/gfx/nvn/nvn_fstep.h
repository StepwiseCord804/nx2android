// Frame step in whole vsyncs (pure function, shared by Mac / iOS; unit test tests/t_fstep.c). The rewriter's frame-step stubs (patch_nso.py FRAME_STEP: Tears of the Kingdom 1.4.3,
// Breath of the Wild 1.9.0) step the game by the vsyncs (1/60 s) the host hands them each frame, and the host keeps each frame on screen for k vsyncs (hle_nvn.c present_itv).
// At a steady rate the step is the time on screen: even motion, and only steps the games' own interval logic uses (60 / 30 / 20 fps). Real time the game falls behind (a late
// frame, a hitch) is a debt paid back one extra vsync per frame, so over time game time = real time. k follows the frames' cost: three late frames in a row step up to the cost
// (30 fps when 60 does not hold: no 40 fps steps on 120 Hz screens); 30 frames in a row whose cost would fit k − 1 try it, and a trial that fails waits twice as long before
// the next (1 s → 8 s), so a device on the edge does not flap.
// A probe is a trial back to kmin that the cost does not justify: while the caller reports the CPU slowed for reasons other than heat (an iPhone's performance controller
// parks a game that waits out a long hold on the efficiency cores at half the clock, where its cost never fits k − 1 again), the hold-off alone starts one. Its first
// FSTEP_GRACE frames may be late without failing it, the time the controller needs to raise the clock for the shorter deadline; after them it is judged like a trial.
// A probe that holds leaves the hold-off as it is, and the run at kmin it starts must last FSTEP_HOLD_MAX (8 s) before the hold-off returns to 1 s: a shorter one counts as
// a failed probe, so a CPU that really cannot hold kmin is not probed every second.
// A step up after a run at kmin of FSTEP_HOLD_MAX keeps the cost that held there, and a cost at the longer hold of at most FSTEP_SAME times it starts a probe too: the scene
// costs what it did, so the step up came from a hitch (Breath of the Wild on an iPhone: pipeline compiles after a cutscene). The fit trial alone does not bring such a game
// back: an iPhone lowers its GPU clock until the work fills most of the frame, so a GPU-bound game's cost sits near FSTEP_FIT at either hold (BotW: GPU 12.8–15.2 ms at hold
// 2, p50, where hold 1 had held for minutes; the same 4,900 draws took 5.8 ms after a trip to the background and 13.5 ms half a minute later).
// Steady mode (steady, set by the caller, in vsyncs; 0 = off, and nothing below changes a step): a scene or a phone at the edge of kmin holds it for a second or ten, drops, and
// comes back a second later, for as long as it is there: a trial that holds 30 frames returns the hold-off to 1 s, and so does a probe whose run lasts 8 s. 60 and 30 in turn look
// worse than 30, and the turbo that serves every return keeps the phone hot. So a return to kmin whose run ends within FSTEP_STEADY_RUN counts as failed, and after
// FSTEP_STEADY_N of them in a row (one while hot: the caller's report of thermal pressure) the step settles: no trial or probe to kmin for steady vsyncs, or for up to
// FSTEP_STEADY_HOT times that while it stays hot (coming back as soon as it is cool). A run at kmin of FSTEP_STEADY_RUN clears the count. The Android host lets the turbo go
// while settled (perf_android.c turbo_need), and what the frames then cost says nothing about kmin; so after a settle the first FSTEP_STEADY_WARM vsyncs bring the turbo
// back, and then the rules above decide for FSTEP_STEADY_OPEN. No return by then settles again: the step waits at the longer hold with the turbo off, not on. A scene that never
// fits kmin settles the same way, after steady vsyncs. Hold 2 to 3 and back follows the rules above in every state
#pragma once
#include <math.h>
#include <stdint.h>

#define FSTEP_MAX 3           // the largest step: both games' own interval logic uses 1–3 (BotW clamps to [2, 3], TOTK picks 2 or 3), so their integer readers never see 4
#define FSTEP_LATE 0.1        // a frame is late when it or its GPU work took this many vsyncs (1.7 ms) more than k: 53 fps is not 60 (start-to-start jitter on time is well below)
#define FSTEP_FIT 0.85        // a frame would fit k − 1 when its cost is at most this share of it
#define FSTEP_RUN 30          // frames in a row that fit k − 1 before a trial, and frames a trial must hold
#define FSTEP_DEBT_MAX 15.0   // debt kept at most (0.25 s): the rest of a long stall (a load) is dropped, not replayed
#define FSTEP_HOLD0 60.0      // vsyncs since the last step up before a trial: 1 s, doubled after each failed trial up to 8 s
#define FSTEP_HOLD_MAX 480.0
#define FSTEP_GRACE 30        // a probe's first frames, whose lateness neither fails it nor counts toward a step up (the controller lowered the clock within 10 frames of a step to 30)
#define FSTEP_SAME 1.1        // the cost at the longer hold against the cost that held kmin: at most this much is the same scene (BotW at hold 2: 1.0–1.07 times its hold-1 GPU time)
#define FSTEP_STEADY_RUN 1800.0   // steady mode: a return to kmin must last this many vsyncs (30 s) not to count as failed
#define FSTEP_STEADY_N 3          // failed returns in a row before it settles; one while hot
#define FSTEP_STEADY_HOT 4        // while hot it stays settled up to this many times as long
#define FSTEP_STEADY_WARM 180.0   // 3 s at hold 2 = 90 presents: DM_GPU_TURBO=need looks every 60
#define FSTEP_STEADY_OPEN 600.0   // 10 s for the ordinary rules (their longest hold-off is 8 s) after that, or after a failed return
#define FSTEP_GAME_WAIT 10    // a trial's frames, at most, that wait for the game's own interval to follow the shorter hold (game_k)

typedef struct {
    int k, step;              // vsyncs each frame stays on screen; the step handed to the game for the next frame (k, or k + 1 while paying back)
    int kmin;                 // the last call's kmin (a lower one takes effect at once)
    double debt;              // real time the game is behind, in vsyncs
    int late_run, fit_run, trial;   // late frames in a row; frames in a row whose cost fits k − 1; frames left of a trial at k − 1 (0 = none)
    int probe, grace;         // 1: the trial in progress is a probe; 2: a probe held and its run at kmin has not ended yet; frames left of the probe's grace
    double hold, since;       // vsyncs a trial waits for after a step up; vsyncs since the last step up
    double shown_slack;       // vsyncs a frame on time may show longer than k (set by the caller): one refresh on screens whose rate is not a multiple of 60; the cost keeps FSTEP_LATE
    double run, crun, cref;   // vsyncs at kmin in a row; the cost of its frames on time (running mean; not during a probe's trial, whose frames run while the clock rises);
                              // crun when the last run of FSTEP_HOLD_MAX or more ended in a step up (0 = none yet)
    double ccur; int ck, cn;  // the cost of the frames on time at the longer hold ck (running mean) and their count
    int ckmin;                // the kmin run, crun and cref belong to
    double steady; int hot;   // steady mode, set by the caller: how long it stays settled, in vsyncs (0 = off); thermal pressure
    int settled, ret, bad;    // no return to kmin is tried; the run at kmin began with a trial or a probe; returns in a row that failed
    double st, warm;          // vsyncs settled, or since the last step up or settle; what is left of the turbo's return after a settle
    int game_k, gwait;        // the game's own present interval (set by the caller before each call; 0 = unknown); a trial's frames so far that waited for it
    uint64_t late, paid, ups, downs, failed, probes, settles; double dropped;   // statistics for the log
} nvn_fstep;

// Whether the cost at the longer hold is the cost that held kmin (a probe without a slowed report)
static inline int nvn_fstep_same(const nvn_fstep *s) { return s->cref > 0 && s->cn >= FSTEP_RUN && s->ccur <= FSTEP_SAME * s->cref; }

// Steady mode, once a frame after the step up's check: whether a trial or a probe to kmin has to wait. up: this frame stepped up from kmin
static inline int nvn_fstep_steady(nvn_fstep *s, double shown, int kmin, int up) {
    if (s->steady <= 0) { s->settled = 0; return 0; }
    if (s->k <= kmin) { s->settled = 0; s->st = s->warm = 0; if (s->run >= FSTEP_STEADY_RUN) s->ret = s->bad = 0; return 0; }
    int was = s->settled;
    if (up) { s->bad = s->ret ? s->bad + 1 : 0; s->ret = 0; s->st = s->warm = 0; s->settled = s->bad >= (s->hot ? 1 : FSTEP_STEADY_N); }   // (a run of FSTEP_STEADY_RUN has cleared ret)
    else {
        s->st += shown; s->warm = s->warm > shown ? s->warm - shown : 0;
        if (s->settled) { if (s->st >= s->steady * (s->hot ? FSTEP_STEADY_HOT : 1)) { s->settled = 0; s->st = 0; s->warm = FSTEP_STEADY_WARM; if (!s->bad) s->bad = 1; } }
        else if (s->st >= (s->bad || s->hot ? FSTEP_STEADY_WARM + FSTEP_STEADY_OPEN : s->steady)) { s->settled = 1; s->st = s->warm = 0; }
    }
    s->settles += s->settled && !was;
    return s->settled || s->warm > 0;
}

// Once per frame. shown: real time since the previous frame's start, in vsyncs; cost: the frame's work, max(CPU, GPU), in vsyncs (a GPU that cannot keep up makes frames late too); kmin: 1 at a 60 fps cap, 2 at 30;
// kmax: the longest hold (FSTEP_MAX; 2 at a 30 fps cap, where the display link runs at 30 Hz and holds only even counts); fixed: a step the game has set itself (BotW's
// VFR override; 0 = none), which the host then holds as it is; slow: the CPU runs below its speed for reasons other than heat, so a cost above k − 1 is no evidence
// against kmin (probes). Returns the step for the next frame; s->k is how long that frame stays on screen
static inline int nvn_fstep_next(nvn_fstep *s, double shown, double cost, int kmin, int kmax, int fixed, int slow) {
    if (kmin < 1) kmin = 1;
    if (kmax > FSTEP_MAX) kmax = FSTEP_MAX;
    if (kmax < kmin) kmax = kmin;
    if (!s->hold) s->hold = FSTEP_HOLD0;
    if (fixed > 0) {   // the game's own step: speed is right by construction, nothing to pay back
        s->k = s->step = fixed < FSTEP_MAX ? fixed : FSTEP_MAX;
        s->debt = 0; s->late_run = s->fit_run = s->trial = s->probe = s->grace = 0; s->run = 0; s->settled = s->ret = 0; s->st = s->warm = 0;
        s->kmin = FSTEP_MAX + 1;   // when it ends, k starts again from kmin
        return s->step;
    }
    if (!s->k) { s->k = s->step = s->kmin = kmin; return s->step; }   // first frame: nothing measured yet
    int held = s->k;   // the frame that just ended stayed on screen this long
    s->debt += shown - s->step;
    if (s->debt > FSTEP_DEBT_MAX) { s->dropped += s->debt - FSTEP_DEBT_MAX; s->debt = FSTEP_DEBT_MAX; }
    if (s->debt < -1) s->debt = -1;   // ahead (a frame shorter than its step): nothing slows the game down, so at most one vsync is remembered
    s->since += shown;
    if (kmin < s->kmin || s->k < kmin) s->k = kmin;   // the cap rose (a movie or the game's own step ended) or fell
    if (s->k > kmax) s->k = kmax;
    s->kmin = kmin;
    // The game's own interval logic (Breath of the Wild, Tears of the Kingdom: present intervals 1-3) waits its interval out itself, so the first frames of a trial below the
    // game's interval cost the game's interval: they are late until the game follows the shorter hold. On an AYN Odin 3, BotW set interval 3 after a hitch while loading a
    // save; every trial at hold 2 then saw 3 frames at a cost of 3.0 vsyncs (the scene's own cost was 0.3-0.6) and failed, the game went back to 3 within 100 ms, and it ran
    // at 20 fps for a minute until the pause menu broke the loop. Up to FSTEP_GAME_WAIT frames of a trial, while the game's interval is above the hold, count as its grace
    int gwait = s->trial && s->game_k > s->k && s->gwait < FSTEP_GAME_WAIT;
    if (gwait) s->gwait++;
    int late = shown > held + FSTEP_LATE + s->shown_slack || cost > held + FSTEP_LATE, grace = s->grace > 0 || gwait;
    if (s->grace > 0) s->grace--;
    if (late) { s->late++; s->late_run = grace ? 0 : s->late_run + 1; s->fit_run = 0; } else s->late_run = 0;
    // The cost of the frames on time (a hitch is not what the scene costs): at kmin, and at the longer hold
    if (kmin != s->ckmin) { s->ckmin = kmin; s->run = s->crun = s->cref = 0; s->ret = 0; }
    if (held <= kmin) { s->run += shown; s->cn = 0; if (!late && s->probe != 1) s->crun = s->crun > 0 ? s->crun + (cost - s->crun) / 32 : cost; }
    else {
        s->run = 0;
        if (held != s->ck) { s->ck = held; s->cn = 0; }
        if (!late) { s->ccur = s->cn ? s->ccur + (cost - s->ccur) / 8 : cost; s->cn++; }
    }
    int up = 0;
    if (s->late_run >= 3 && s->k < kmax) {   // step up to the cost, at least one vsync
        int want = (int)ceil(cost - 0.05);
        if (want < s->k + 1) want = s->k + 1;
        if (want > kmax) want = kmax;
        if (s->trial || (s->probe == 2 && s->since < FSTEP_HOLD_MAX)) { s->failed++; s->trial = 0; s->hold = s->hold * 2 < FSTEP_HOLD_MAX ? s->hold * 2 : FSTEP_HOLD_MAX; }
        else if (s->probe == 2) s->hold = FSTEP_HOLD0;   // the probe's run at kmin lasted
        if (held == kmin && s->run >= FSTEP_HOLD_MAX) s->cref = s->crun;   // kmin held 8 s at this cost
        up = s->k <= kmin; s->k = want; s->ups++; s->late_run = s->fit_run = 0; s->since = 0; s->probe = 0;
    } else if (s->trial && !grace && !--s->trial) { if (s->probe) { s->probe = 2; s->since = 0; } else s->hold = FSTEP_HOLD0; }   // the trial held (a probe's run at kmin is judged at the next step up)
    if (!late) s->fit_run = s->k > kmin && cost <= FSTEP_FIT * (s->k - 1) ? s->fit_run + 1 : 0;
    int wait = nvn_fstep_steady(s, shown, kmin, up);
    if (s->fit_run >= FSTEP_RUN && s->since >= s->hold && !s->trial && !(wait && s->k - 1 <= kmin)) { s->k--; s->downs++; s->trial = FSTEP_RUN; s->fit_run = 0; s->ret = s->k <= kmin; s->gwait = 0; }
    else if (!wait && (slow || nvn_fstep_same(s)) && s->k > kmin && s->since >= s->hold && !s->trial) {   // probe: straight to kmin, so the controller sees the whole deadline
        s->k = kmin; s->downs++; s->probes++; s->trial = FSTEP_RUN; s->probe = 1; s->grace = FSTEP_GRACE; s->fit_run = s->late_run = 0; s->ret = 1; s->gwait = 0;
    }
    s->step = s->k + (s->debt >= 1 && s->k < FSTEP_MAX);
    s->paid += s->step > s->k;
    return s->step;
}

// The GPU clock follows the hold too: Breath of the Wild on an iPhone went from 14.4 to about 25 ms of GPU time a frame at hold 2 with the same 4,900 draws, the CPU still on its
// performance cores, so its cost never fitted hold 1 again. The GPU counts as slowed (another reason for nvn_fstep_next's slow) when its time at a hold above kmin is at least
// FSTEP_GPU_SLOW times its time at kmin and it alone does not fit k − 1 (a GPU at 3 ms of 17, 6 times its time on a loading screen, is not what holds a frame back).
// The reference is not updated during a probe's grace (its frames run while the clock is still rising). The probe's frames after the grace ran at kmin with the clock up:
// they move the reference half-way each, so a scene that is heavy at every hold stops calling the GPU slowed after a failed probe. Tears of the Kingdom on the Y700 kept a
// reference from its title screen (0.1 vsyncs), so its open world (GPU 1.4-1.9 vsyncs at every hold) was "15 times slower" for good: 27 probes in 66 s, each a burst of
// late frames that sent the hold to 3 (20 fps), and every trial back from 3 to 2 that held set the hold-off back to 1 s
#define FSTEP_GPU_SLOW 1.3    // GPU time at the longer hold against its time at kmin
#define FSTEP_GPU_N 30        // frames at the longer hold before the comparison counts
typedef struct { double ref, cur; int n, k; } nvn_fgpu;   // GPU time at kmin (running mean); at the current hold k and its frame count
static inline int nvn_fgpu_slow(const nvn_fgpu *g) { return g->n >= FSTEP_GPU_N && g->ref > 0 && g->cur >= FSTEP_GPU_SLOW * g->ref && g->cur > FSTEP_FIT * (g->k - 1); }
// What nvn_fstep_gpu_slowed's probe takes: 0 no probe's trial, 1 a probe's trial in its grace, 2 a probe's trial after it
static inline int nvn_fstep_probe_phase(const nvn_fstep *s) { return s->probe != 1 ? 0 : s->grace > 0 ? 1 : 2; }
// Once per frame, with the frame's GPU time (vsyncs; 0 = none finished yet), the hold it ran under and the probe phase (nvn_fstep_probe_phase)
static inline int nvn_fstep_gpu_slowed(nvn_fgpu *g, double gpu, int k, int kmin, int probe) {
    if (gpu <= 0) return nvn_fgpu_slow(g);
    if (k <= kmin) { if (probe != 1) g->ref = g->ref > 0 ? g->ref + (gpu - g->ref) / (probe == 2 ? 2 : 32) : gpu; g->n = 0; g->k = k; return 0; }
    if (k != g->k) { g->k = k; g->n = 0; }
    g->cur = g->n ? g->cur + (gpu - g->cur) / 8 : gpu; g->n++;
    return nvn_fgpu_slow(g);
}
