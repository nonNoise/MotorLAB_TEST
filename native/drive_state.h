#pragma once

static inline int valid_samples(int kind,int count) {
    return count==4000 || (kind==1 && (count==500 || count==1000 || count==2000));
}

// 500, 1000, 2000 and 4000 samples give 1/8, 1/4, 1/2 and full scale.
static inline int hold_limit(int ceiling,int count) {
    int scaled=(int)((long long)ceiling*count/4000);
    return scaled>0?scaled:1;
}

enum phase { WAIT, READY, SWITCH, ENABLE, RECORD, STOP };
// CiA 402 statusword 6041h. Bit 4 (voltage enabled) is independent of the
// state mask. None of these predicates verifies physical isolation.
static inline int drive_fault(unsigned sw) {
    return (sw & 0x004f)==0x0008;
}
static inline int switch_on_disabled(unsigned sw) {
    return (sw & 0x004f)==0x0040;
}
static inline int ready_to_switch_on(unsigned sw) {
    return (sw & 0x006f)==0x0021;
}
static inline int idle_state(int kind,unsigned sw) {
    return switch_on_disabled(sw) || ((kind==0 || kind==1) && ready_to_switch_on(sw));
}
// 603Fh (fault) is recorded but no longer blocks start or stop confirmation.
static inline int idle_sample(int kind,unsigned sw,int good,int mode,int fault,int speed) {
    (void)fault;
    return good && mode==8 && !speed && idle_state(kind,sw);
}

// A faulted drive is reset automatically before each test so the batch
// keeps going: send a rising edge on controlword bit 7 (0x80), then 0.
static inline int fault_reset_control(unsigned sw,int previous_cw) {
    if (!drive_fault(sw)) return 0;
    return previous_cw==0x80 ? 0 : 0x80;
}

// A hold must start from rest. After a hold, count only feedback following
// zero controlwords, never the samples from the quick-stop interval.
struct rest_window {
    int count,position,ready;
};
static inline int hold_rest(struct rest_window *w,int valid,unsigned sw,int position,int previous_cw) {
    int ready=ready_to_switch_on(sw);
    if (!valid || previous_cw!=0 || !idle_state(1,sw)) {
        w->count=0;
        return 0;
    }
    if (w->position!=position || w->ready!=ready) w->count=0;
    w->position=position;
    w->ready=ready;
    return ++w->count;
}

// Advance only after the drive reports the matching 6041h state.
static inline int enable_step(enum phase *phase,int kind,unsigned sw,int previous_cw) {
    unsigned bits=sw & 0x6f;
    switch (*phase) {
    case READY:
        if (ready_to_switch_on(sw)) *phase=SWITCH;
        else if (!switch_on_disabled(sw)) return -1;
        return 6;
    case SWITCH:
        if (bits==0x23 && (kind!=1 || previous_cw==7)) *phase=ENABLE;
        else if (bits!=0x21) return -1;
        return 7;
    case ENABLE:
        if (bits==0x27 && (kind!=1 || previous_cw==15)) *phase=RECORD;
        else if (bits!=0x23) return -1;
        return 15;
    default:
        return -1;
    }
}
