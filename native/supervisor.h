#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <math.h>

// Pure RT checks. No allocation, locks, IPC, filesystem or Python calls.
// A zero result only permits the existing phase machine to continue.
static inline int feedback_ceiling(int command_limit,int approved,int recording,int n,int pre,int duration) {
    // Standstill checks retain the original cap. Only a valid motion window
    // may have an independently confirmed instantaneous feedback ceiling.
    return recording && approved>0 && n>=pre && n-pre<duration ? approved : command_limit;
}

struct safety_input {
    int active, watchdog, late, valid, status, fault, mode, required_mode;
    int32_t actual, speed, travel, velocity, following, lower, upper;
    int64_t base, command;
};

static inline int supervise_cycle(struct safety_input x) {
    if (!x.watchdog) return 10;
    if (x.active && x.late) return 11;
    if (!x.valid) return x.active ? 12 : 0;
    if ((x.status&8) || x.fault) return 13;
    if (!x.active) return 0;
    if (x.actual<x.lower || x.actual>x.upper) return 16;
    if (x.mode!=x.required_mode || llabs(x.actual-x.base)>x.travel ||
        llabs((int64_t)x.speed)>x.velocity || llabs(x.command-x.actual)>x.following) return 14;
    return 0;
}

// Check the continuous command before pulse rounding, and independently
// bound the outgoing integer position and its per-cycle increment.
static inline int supervise_output(int64_t command,int64_t previous,int64_t base,
        int lower,int upper,int travel,int velocity,double acceleration,double ceiling) {
    if (command<lower || command>upper || llabs(command-base)>=travel) return 16;
    if (!isfinite(acceleration) || fabs(acceleration)>ceiling+1e-3 ||
        llabs(command-previous)>(velocity+999LL)/1000) return 14;
    return 0;
}
