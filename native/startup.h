#pragma once
#include <stdint.h>
#include <signal.h>
#include "model_config.h"
enum action { REFUSE, UNCHANGED, RECOVER, TO_PREOP };
static inline int matches(uint32_t vendor,uint32_t product,uint32_t revision) {
    return vendor==VENDOR && product==PRODUCT && revision==MODEL_REVISION;
}
static inline enum action startup_plan(unsigned al,unsigned error) {
    // ESC AL status bit 4 and the IgH error flag are distinct.
    if (al==1 && !error) return TO_PREOP;
    if ((al==4 || al==2 || al==1) && error) return RECOVER;
    if (al==0x14 || al==0x12 || al==0x11) return RECOVER;
    if (!error && (al==2 || al==4 || al==8)) return UNCHANGED;
    return REFUSE;
}
static inline int can_request(int step,unsigned al,unsigned error) {
    if (step==1) return al==1 && !error;
    return startup_plan(al,error)==RECOVER || (al==4 && !error);
}
int startup(const volatile sig_atomic_t *quit);
// Before 01: always cycle the slave INIT -> PREOP (EtherCAT state reset).
// Best effort: returns 0 when PREOP is reached, -1 otherwise.
int slave_reset(const volatile sig_atomic_t *quit);
