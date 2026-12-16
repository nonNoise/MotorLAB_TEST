// Exercise the real startup sequence with a simulated master and no IgH or CLI.
#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../native/startup.h"
#define STARTUP_TEST
#define EC_AL_STATE_INIT 1
#define EC_AL_STATE_PREOP 2
typedef int ec_master_t;
typedef struct {unsigned link_up,scan_busy,slave_count;} ec_master_info_t;
typedef struct {unsigned serial_number,vendor_id,product_code,revision_number,al_state,error_flag;} ec_slave_info_t;
static ec_slave_info_t axis;
static int mode,master,locks,releases,reads,calls;
static volatile sig_atomic_t quit;
static ec_master_t *ecrt_open_master(unsigned idx) {assert(!idx);return &master;}
static int ecrt_master(ec_master_t *m,ec_master_info_t *mi) {
    assert(m==&master);
    *mi=(ec_master_info_t){1,0,mode==1?2:1};
    return 0;
}
static int ecrt_master_get_slave(ec_master_t *m,int idx,ec_slave_info_t *s) {
    assert(m==&master && !idx); *s=axis;return 0;
}
static int ecrt_master_reserve(ec_master_t *m) {
    assert(m==&master);
    locks++;
    if (mode==2) return -1;
    if (mode==3) {axis.al_state=2;axis.error_flag=0;}
    if (mode==4) axis.serial_number++;
    return 0;
}
static void ecrt_release_master(ec_master_t *m) {assert(m==&master);releases++;}
static void usleep(int delay) {(void)delay;}
static int command(const char *state) {
    if (!state) {reads++;return 0;}
    assert(locks==1);
    calls++;
    assert(!strcmp(state,calls==1 && reads?"INIT":"PREOP"));
    if (mode==5) return 1;
    if (mode!=6) {axis.al_state=!strcmp(state,"INIT")?1:2;axis.error_flag=0;}
    if (mode==7) quit=1;
    return 0;
}
#include "../native/startup.c"
static void check(unsigned al,unsigned flag,int scenario,int success,int writes) {
    axis=(ec_slave_info_t){42,VENDOR,PRODUCT,scenario==8?3:1,al,flag};
    mode=scenario;
    locks=releases=reads=calls=quit=0;
    assert((startup(&quit)==0)==success);
    assert(releases==1 && calls==writes);
    if (scenario==1 || scenario==8 || (al==8 && flag)) assert(!locks && !reads);
}
int main(void) {
    check(4,1,0,1,2);
    check(0x14,0,0,1,2);
    check(1,0,0,1,1);
    for (int al=2;al<=8;al*=2) check(al,0,0,1,0);
    check(8,1,0,0,0);
    check(4,1,1,0,0); // multiple devices
    check(4,1,2,0,0); // reserved by another app
    check(4,1,3,1,0); // PREOP reached during reservation
    check(4,1,4,0,0); // serial changed
    check(4,1,5,0,1); // rejected command
    check(4,1,6,0,1); // persistent error
    check(4,1,7,0,1); // interrupted
    check(4,1,8,0,0); // revision mismatch
    // slave_reset before 01: always INIT then PREOP, healthy or not.
    for (unsigned al=1;al<=8;al*=2)
        for (unsigned flag=0;flag<=1;flag++) {
            axis=(ec_slave_info_t){42,VENDOR,PRODUCT,1,al,flag};
            mode=0;
            locks=releases=reads=calls=quit=0;
            assert(slave_reset(&quit)==0);
            assert(releases==1 && locks==1 && reads==1 && calls==2);
            assert(axis.al_state==2 && !axis.error_flag);
        }
    axis=(ec_slave_info_t){42,VENDOR,PRODUCT,1,2,0};
    mode=5; locks=releases=reads=calls=quit=0;
    assert(slave_reset(&quit)==-1 && releases==1); // rejected command
    puts("startup: 15 scenarios + slave_reset passed");
}
