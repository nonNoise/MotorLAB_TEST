// Single-axis LC-EH V1.2 / TLC57-E. IgH 1.6 userspace, Linux.
#define _GNU_SOURCE
#include <ecrt.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define PERIOD 1000000LL
#define VENDOR 0xa79
#define PRODUCT 0x3000
static volatile sig_atomic_t interrupted;
static void cancel(int sig) { (void)sig; interrupted=1; }
static int64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (int64_t)t.tv_sec*1000000000+t.tv_nsec;
}
static int number(char *s) {
    char *end;
    long v=strtol(s,&end,10);
    if (!*s || *end || v>INT_MAX || v< -INT_MAX) exit(64);
    return (int)v;
}
static ec_pdo_entry_info_t rx[]={
    {0x6040,0,16},{0x607a,0,32},{0x60ff,0,32},{0x60b8,0,16},{0x60fe,1,32}
};
static ec_pdo_entry_info_t tx[]={
    {0x603f,0,16},{0x6041,0,16},{0x6064,0,32},{0x60fd,0,32},
    {0x606c,0,32},{0x60f4,0,32},{0x60b9,0,16},{0x60ba,0,32},
    {0x60bb,0,32},{0x60bc,0,32},{0x60bd,0,32},{0x6061,0,8}
};
static ec_pdo_info_t pdos[]={{0x1600,5,rx},{0x1a00,12,tx}};
static ec_sync_info_t syncs[]={
    {2,EC_DIR_OUTPUT,1,pdos,EC_WD_ENABLE},
    {3,EC_DIR_INPUT,1,pdos+1,EC_WD_DISABLE}
};
enum phase { WAIT, READY, SWITCH, ENABLE, RECORD, STOP };
static int offset(ec_slave_config_t *sc,ec_domain_t *d,unsigned idx) {
    int n=ecrt_slave_config_reg_pdo_entry(sc,idx,0,d,NULL);
    if (n<0) exit(65);
    return n;
}
int main(int argc,char **argv) {
    if (argc!=7 || strcmp(argv[1],"--motorlab-v1")) return 64;
    int kind=number(argv[2]),delta=number(argv[3]),travel=number(argv[4]);
    int velocity=number(argv[5]),following=number(argv[6]);
    if (kind<0 || kind>2 || travel<=0 || velocity<=0 || following<=0 ||
        (kind==2 ? !delta : delta!=0) || abs(delta)>=travel ||
        2LL*abs(delta)>velocity) return 64;
    signal(SIGTERM,cancel); signal(SIGINT,cancel); signal(SIGPIPE,SIG_IGN);
    if (fcntl(0,F_SETFL,O_NONBLOCK)<0 || fcntl(1,F_SETFL,O_NONBLOCK)<0) return 65;
    ec_master_t *m=ecrt_request_master(0);
    ec_slave_info_t si;
    ec_master_info_t mi;
    if (!m || ecrt_master(m,&mi) || mi.slave_count!=1 || mi.scan_busy ||
        ecrt_master_get_slave(m,0,&si) || si.vendor_id!=VENDOR ||
        si.product_code!=PRODUCT || si.revision_number!=1 || si.error_flag) return 66;
    ec_domain_t *d=ecrt_master_create_domain(m);
    ec_slave_config_t *sc=ecrt_master_slave_config(m,0,0,VENDOR,PRODUCT);
    if (!sc || !d || ecrt_slave_config_pdos(sc,2,syncs) ||
        ecrt_slave_config_dc(sc,0x300,PERIOD,0,0,0) ||
        ecrt_slave_config_sdo8(sc,0x6060,0,8)) return 67;
    int cw=offset(sc,d,0x6040),target=offset(sc,d,0x607a);
    int sw=offset(sc,d,0x6041),pos=offset(sc,d,0x6064),vel=offset(sc,d,0x606c);
    int mode=offset(sc,d,0x6061),err=offset(sc,d,0x603f);
    if (ecrt_master_application_time(m,now_ns()) || ecrt_master_activate(m)) return 68;
    uint8_t *p=ecrt_domain_data(d);
    struct sched_param rt={.sched_priority=50};
    if (!p || mlockall(MCL_CURRENT|MCL_FUTURE) || sched_setscheduler(0,SCHED_FIFO,&rt)) return 69;
    memset(p+cw,0,16);
    enum phase state=WAIT;
    int stable=0,n=0,reason=0,stopping=0,stopped=0,armed=0;
    int64_t next=now_ns(),heartbeat=next,begin=next,first=0,base=0,cmd=0;
    for (;;) {
        next+=PERIOD;
        struct timespec deadline={next/1000000000,next%1000000000};
        int rc=clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&deadline,NULL);
        int64_t now=now_ns();
        char buf[128];
        ssize_t len=read(0,buf,sizeof buf);
        if (len>0) {
            heartbeat=now;
            if (memchr(buf,'!',len)) interrupted=1;
        }
        if (len==0 || interrupted || now-heartbeat>500*PERIOD) reason=10;
        if (rc || now-next>=PERIOD) {
            if (state!=WAIT) reason=11;
            next=now;
        }
        ec_domain_state_t ds={0};
        ec_slave_config_state_t ss={0};
        ec_master_state_t ms={0};
        int good=!ecrt_master_application_time(m,now) && !ecrt_master_receive(m) &&
            !ecrt_domain_process(d) && !ecrt_domain_state(d,&ds) &&
            !ecrt_slave_config_state(sc,&ss) && !ecrt_master_state(m,&ms) &&
            ms.link_up && ms.slaves_responding==1 && ss.online && ss.operational &&
            ds.wc_state==EC_WC_COMPLETE;
        int status=EC_READ_U16(p+sw),bits=status&0x6f;
        int32_t actual=EC_READ_S32(p+pos),speed=EC_READ_S32(p+vel);
        int fault=EC_READ_U16(p+err),display=EC_READ_S8(p+mode);
        int disabled=(status&0x4f)==0x40;
        if (!good && state!=WAIT) reason=12;
        if (good && ((status&8) || fault)) reason=13;
        if (state!=WAIT && state!=STOP && (display!=8 ||
            llabs((int64_t)actual-base)>travel || llabs((int64_t)speed)>velocity ||
            llabs(cmd-actual)>following)) reason=14;
        if (state!=STOP && now-begin>15000*PERIOD) reason=15;
        if (reason) state=STOP;
        int control=0;
        switch(state) {
        case WAIT:
            if (good) cmd=base=actual;
            if (good && disabled && display==8 && speed==0) stable++; else stable=0;
            if (stable>=100) {
                if (base+delta>INT_MAX || base+delta<INT_MIN) reason=16;
                else state=kind ? READY : RECORD;
            }
            break;
        case READY:
            if (!disabled && bits!=0x21) reason=17;
            else { control=6; if (bits==0x21) state=SWITCH; }
            break;
        case SWITCH:
            if (bits!=0x21 && bits!=0x23) reason=17;
            else { control=7; if (bits==0x23) state=ENABLE; }
            break;
        case ENABLE:
            if (bits!=0x23 && bits!=0x27) reason=17;
            else { control=15; armed=1; if (bits==0x27) state=RECORD; }
            break;
        case RECORD: {
            if (kind ? bits!=0x27 : !disabled) {reason=17;break;}
            control=kind ? 15 : 0;
            if (!n) first=now;
            // One second smoothstep, bounded slope <= 1.5 * displacement/s.
            double u=n<1000?0:n>=2000?1:(n-1000)/1000.0;
            cmd=base+(int64_t)(delta*u*u*(3-2*u));
            int64_t row[]={n,now-first,cmd,actual,speed,status,display,fault,ds.working_counter,now-next};
            if (write(1,row,sizeof row)!=(ssize_t)sizeof row) reason=18;
            if (++n==4000) {
                if (speed || llabs(cmd-actual)>following) reason=19;
                state=STOP;
            }
            break;
        }
        case STOP:
            if (good && disabled && !speed && !fault && display==8) stopped++; else stopped=0;
            if (stopped>=100) {
                ecrt_release_master(m);
                return reason;
            }
            if (++stopping>2000) {ecrt_release_master(m);return 70;}
            break;
        }
        if (reason || state==STOP) {
            state=STOP;
            control=(armed && stopping<100 && (!good || !disabled)) ? 2 : 0;
        }
        EC_WRITE_S32(p+target,(int32_t)cmd);
        EC_WRITE_U16(p+cw,control);
        if (ecrt_master_sync_reference_clock(m) || ecrt_master_sync_slave_clocks(m)) reason=20;
        if (ecrt_domain_queue(d) || ecrt_master_send(m)<0) reason=21;
    }
}
