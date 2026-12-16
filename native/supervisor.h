#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <math.h>

// Pure RT checks. No allocation, locks, IPC, filesystem or Python calls.
// A zero result only permits the existing phase machine to continue.
//
// Limiter removed: position, travel, velocity, following, acceleration and
// mode limits no longer stop a run, and EtherCAT/drive status errors
// (late cycle, invalid PDO data, 6041h Fault, 603Fh) are only recorded.
// Only the heartbeat/stop request (watchdog) still ends a run.
static inline int feedback_ceiling(int command_limit,int approved,int recording,int n,int pre,int duration) {
    return recording && approved>0 && n>=pre && n-pre<duration ? approved : command_limit;
}

struct safety_input {
    int active, watchdog, late, valid, status, fault, mode, required_mode;
    int32_t actual, speed, travel, velocity, following, lower, upper;
    int64_t base, command;
};

static inline int supervise_cycle(struct safety_input x) {
    if (!x.watchdog) return 10;
    return 0;
}

// Output limits removed. Kept for the call site and the snapshot layout.
static inline int supervise_output(int64_t command,int64_t previous,int64_t base,
        int lower,int upper,int travel,int velocity,double acceleration,double ceiling) {
    (void)command; (void)previous; (void)base; (void)lower; (void)upper;
    (void)travel; (void)velocity; (void)acceleration; (void)ceiling;
    return 0;
}
