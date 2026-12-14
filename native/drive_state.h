#pragma once
// CiA 402 statusword 6041h. Bit 4 (voltage enabled) is independent of the
// state mask. None of these predicates verifies physical isolation.
static inline int switch_on_disabled(unsigned sw) {
    return (sw & 0x004f)==0x0040;
}
static inline int ready_to_switch_on(unsigned sw) {
    return (sw & 0x006f)==0x0021;
}
static inline int idle_state(int kind,unsigned sw) {
    return switch_on_disabled(sw) || (kind==0 && ready_to_switch_on(sw));
}
static inline int idle_sample(int kind,unsigned sw,int good,int mode,int fault,int speed) {
    return good && mode==8 && !fault && !speed && idle_state(kind,sw);
}
