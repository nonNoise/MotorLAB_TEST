#pragma once
#include <stdint.h>

// Preallocated before fork. No extra cycles, IPC or logging in the stop path.
enum { TRACE_CAPACITY=201 };
struct stop_point {
    int64_t elapsed_ns;
    int valid,position,speed,status,previous_cw;
};
struct stop_trace {
    int64_t start;
    unsigned count;
    struct stop_point points[TRACE_CAPACITY];
};
static inline void record_stop(struct stop_trace *t,int64_t now,int valid,
        int pos,int speed,int status,int previous_cw) {
    if (t->count>=TRACE_CAPACITY) return;
    if (!t->count) t->start=now;
    t->points[t->count]=(struct stop_point){now-t->start,valid,pos,speed,status,previous_cw};
    t->count++;
}
