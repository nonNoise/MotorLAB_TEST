// Single-axis LC-EH V1.2 / TLC57-E. IgH 1.6 userspace, Linux.
#define _GNU_SOURCE
#include <ecrt.h>
#define MODEL_PDO_TABLES
#include "model_config.h"
#include "engine.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>


#include "startup.h"
#include "supervisor.h"
#include "drive_state.h"
static volatile sig_atomic_t interrupted;
static void cancel(int sig) { (void)sig; interrupted=1; }
static int64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (int64_t)t.tv_sec*1000000000+t.tv_nsec;
}
#define CHECK(call,code) do { \
    int result=(call); \
    if (result) { diagnostic("[ERROR] %s rc=%d",#call,result); return code; } \
} while (0)
static int offset(ec_slave_config_t *sc,ec_domain_t *d,unsigned idx) {
    int n=ecrt_slave_config_reg_pdo_entry(sc,idx,0,d,NULL);
    if (n<0) {diagnostic("[ERROR] PDO index=0x%04x rc=%d",idx,n);exit(65);}
    return n;
}
int run_engine(const int args[6],int monitor,int wave,const struct excitation *signal_plan,const struct hold_guard *guard) {
    int kind=args[0],delta=args[1],travel=args[2],velocity=args[3],following=args[4];
    static int32_t points[MAX_POINTS];
    static double accelerations[MAX_POINTS];
    int32_t low=0,high=0;
    int lower=signal_plan?signal_plan->lower:INT_MIN;
    int upper=signal_plan?signal_plan->upper:INT_MAX;
    if (signal_plan) {
        if (kind!=2 || !compile_signal(signal_plan,args[5],travel,velocity,following,points)) return 64;
        double prev=0,velocity_prev=0;
        for (int i=0;i<args[5];i++) {
            double x=signal_value(signal_plan,i),v=(x-prev)*1000;
            accelerations[i]=(v-velocity_prev)*1000;
            prev=x;
            velocity_prev=v;
            if (points[i]<low) low=points[i];
            if (points[i]>high) high=points[i];
        }
        kind=1; // use the stricter hold rest and enable checks
        delta=0;
    }
    if (kind<0 || kind>2 || (!signal_plan && !valid_samples(kind,args[5])) || travel<=0 || velocity<=0 || following<=0 ||
        (kind==2 ? !delta : delta!=0) || abs(delta)>=travel ||
        2LL*abs(delta)>velocity) return 64;
    signal(SIGTERM,cancel); signal(SIGINT,cancel); signal(SIGPIPE,SIG_IGN);

    diagnostic("[INIT] ecrt_request_master(0)");
    ec_master_t *m=ecrt_request_master(0);
    if (!m) {diagnostic("[ERROR] master 0 取得失敗 / 権限・他プロセスの使用状況を確認");return 66;}
    ec_slave_info_t si;
    ec_master_info_t mi;
    CHECK(ecrt_master(m,&mi),66);
    diagnostic("[MASTER] slaves=%u scan_busy=%u",(unsigned)mi.slave_count,(unsigned)mi.scan_busy);
    if (mi.slave_count!=1 || mi.scan_busy) return 66;
    CHECK(ecrt_master_get_slave(m,0,&si),66);
    diagnostic("[SLAVE] vendor=0x%x product=0x%x revision=%u error=%u",
               si.vendor_id,si.product_code,si.revision_number,(unsigned)si.error_flag);
    if (!matches(si.vendor_id,si.product_code,si.revision_number) || si.error_flag) return 66;
    if (guard && (kind!=1 || si.serial_number!=guard->serial)) return 66;
    if (signal_plan && si.serial_number!=signal_plan->serial) return 66;
    diagnostic("[CONFIG] PDO / DC 1ms / SDO 0x6060");
    ec_domain_t *d=ecrt_master_create_domain(m);
    if (!d) {diagnostic("[ERROR] ecrt_master_create_domain");return 67;}
    ec_slave_config_t *sc=ecrt_master_slave_config(m,0,0,VENDOR,PRODUCT);
    if (!sc) {diagnostic("[ERROR] ecrt_master_slave_config");return 67;}
    CHECK(ecrt_slave_config_pdos(sc,2,syncs),67);
    CHECK(ecrt_slave_config_dc(sc,DC_ASSIGN,PERIOD,0,0,0),67);
    CHECK(ecrt_slave_config_sdo8(sc,MODE_INDEX,0,DRIVE_MODE),67);
    int cw=offset(sc,d,0x6040),target=offset(sc,d,0x607a);
    int sw=offset(sc,d,0x6041),pos=offset(sc,d,0x6064),vel=offset(sc,d,0x606c);
    int mode=offset(sc,d,0x6061),err=offset(sc,d,0x603f);
    diagnostic("[ACTIVATE] ecrt_master_activate");
    CHECK(ecrt_master_application_time(m,now_ns()),68);
    CHECK(ecrt_master_activate(m),68);
    uint8_t *p=ecrt_domain_data(d);
    struct sched_param rt={.sched_priority=50};
    if (!p) {diagnostic("[ERROR] ecrt_domain_data");return 69;}
    struct rlimit limit;
    if (getrlimit(RLIMIT_RTPRIO,&limit)==0)
        diagnostic("[RT] SCHED_FIFO priority=50 / RLIMIT_RTPRIO soft=%llu hard=%llu",
                   (unsigned long long)limit.rlim_cur,(unsigned long long)limit.rlim_max);
    diagnostic("[RT] mlockall");
    if (mlockall(MCL_CURRENT|MCL_FUTURE)) {
        diagnostic("[ERROR] mlockall: %s / sh scripts/start-igh.sh を確認",strerror(errno));return 73;
    }
    if (sched_setscheduler(0,SCHED_FIFO,&rt)) {
        diagnostic("[ERROR] sched_setscheduler: %s / sh scripts/start-igh.sh を確認",strerror(errno));return 72;
    }
    memset(p,0,ecrt_domain_size(d));
    enum phase state=WAIT;
    int stable=0,n=0,reason=0,stopping=0,stopped=0,armed=0;
    int64_t next=now_ns(),heartbeat=next,begin=next,first=0,base=0,cmd=0;
    struct rest_window start_rest={0},stop_rest={0};
    int previous_cw=-1;
    int enable_record=0;
    int64_t report_at=0;
    enum phase last_phase=WAIT;
    int last_reason=0;
    for (;;) {
        next+=PERIOD;
        struct timespec deadline={next/1000000000,next%1000000000};
        int rc=clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&deadline,NULL);
        int64_t now=now_ns();
        char buf[128];
        ssize_t len=read(monitor,buf,sizeof buf);
        if (len>0) {
            heartbeat=now;
            if (memchr(buf,'!',len)) interrupted=1;
        }
        int watchdog=(len>0 || (len<0 && errno==EAGAIN)) && !interrupted && now-heartbeat<=500*PERIOD;
        int late=rc || now-next>=PERIOD;
        if (late) next=now;
        ec_domain_state_t ds={0};
        ec_slave_config_state_t ss={0};
        ec_master_state_t ms={0};
        int good=!ecrt_master_application_time(m,now) && !ecrt_master_receive(m) &&
            !ecrt_domain_process(d) && !ecrt_domain_state(d,&ds) &&
            !ecrt_slave_config_state(sc,&ss) && !ecrt_master_state(m,&ms) &&
            ms.link_up && ms.slaves_responding==1 && ss.online && ss.operational &&
            ds.wc_state==EC_WC_COMPLETE && ds.working_counter>0;
        int status=EC_READ_U16(p+sw),bits=status&0x6f;
        int32_t actual=EC_READ_S32(p+pos),speed=EC_READ_S32(p+vel);
        int fault=EC_READ_U16(p+err),display=EC_READ_S8(p+mode);
        int disabled=switch_on_disabled(status);
        int idle=idle_sample(kind,status,good,display,fault,speed);
        // Output generation always uses the original command limit. The
        // separately approved feedback ceiling applies only during motion.
        int feedback_limit=signal_plan && signal_plan->shape!=HOLD ? feedback_ceiling(velocity,signal_plan->feedback_peak,
            state==RECORD,n,signal_plan->pre,signal_plan->duration) : velocity;
        int trip=supervise_cycle((struct safety_input){
            .active=state!=WAIT && state!=STOP,.watchdog=watchdog,.late=late,.valid=good,
            .status=status,.fault=fault,.mode=display,.required_mode=DRIVE_MODE,.actual=actual,
            .speed=speed,.travel=travel,.velocity=feedback_limit,.following=following,
            .lower=lower,.upper=upper,.base=base,.command=cmd});
        if (!reason) reason=trip;
        if (!reason && state==STOP && (late || !good)) reason=late?11:12;
        if (kind==1 && !armed && (state==READY || state==SWITCH || state==ENABLE)
                && good && (actual!=base || speed)) reason=19;
        if (state!=STOP && now-begin>(15000LL+(signal_plan && state==RECORD?args[5]:0))*PERIOD) reason=15;
        struct snapshot sample={
                .phase=state,.previous_cw=previous_cw,.link=ms.link_up,.slaves=ms.slaves_responding,
                .online=ss.online,.al=ss.al_state,.op=ss.operational,
                .wkc=ds.working_counter,.complete=ds.wc_state==EC_WC_COMPLETE,
                .status=status,.mode=display,.fault=fault,.pos=actual,.speed=speed,
                .count=n,.total=args[5],.stable=state==STOP?stopped:stable,.good=good,.idle_state=idle_state(kind,status),
                .reason=reason,.late_us=(now-next)/1000,
                .required_mode=DRIVE_MODE,.travel=travel,.velocity=feedback_limit,.following=following,
                .base=base,.command=cmd
        };
        if (state!=last_phase || reason!=last_reason || now>=report_at) {
            snapshot(sample);
            last_phase=state;
            last_reason=reason;
            report_at=now+1000*PERIOD;
        }
        if (first_issue->reason==14 && !first_issue->output_check)
            record_stop(stop_trace,now,good && !late,actual,speed,status,previous_cw);
        if (reason) state=STOP;
        int control=0;
        switch(state) {
        case WAIT:
            if (good) cmd=base=actual;
            if (kind==1) stable=hold_rest(&start_rest,idle,status,actual,previous_cw);
            else stable=idle ? stable+1 : 0;
            if (stable>=100) {
                if (guard && base!=guard->center) reason=16;
                else if (signal_plan && (base+low-following<signal_plan->lower ||
                                    base+high+following>signal_plan->upper)) reason=16;
                else if (base+delta>INT_MAX || base+delta<INT_MIN) reason=16;
                else state=kind ? READY : RECORD;
            }
            break;
        case READY:
        case SWITCH:
        case ENABLE:
            control=enable_step(&state,kind,status,previous_cw);
            if (control<0) reason=17;
            if (signal_plan && !armed && control==15) {
                first=now;
                enable_record=1;
            }
            if (control==15) armed=1;
            if (enable_record && !reason) {
                if (n>=signal_plan->pre) {reason=17;break;}
                int64_t row[]={n,now-first,base,actual,speed,status,display,fault,ds.working_counter,now-next};
                if (!emit_sample(wave,row)) reason=18;
                n++;
            }
            break;
        case RECORD: {
            if (kind ? bits!=0x27 : !idle_state(kind,status)) {reason=17;break;}
            if (!kind && speed) {reason=19;break;}
            control=kind ? 15 : 0;
            if (!n) first=now;
            // One second smoothstep, bounded slope <= 1.5 * displacement/s.
            double u=n<1000?0:n>=2000?1:(n-1000)/1000.0;
            int64_t target_cmd=base+(signal_plan?points[n]:(int64_t)(delta*u*u*(3-2*u)));
            sample.acceleration=signal_plan?accelerations[n]:delta*(6.0-12.0*u);
            sample.ceiling=signal_plan?signal_plan->accel:6.0*abs(delta);
            reason=supervise_output(target_cmd,cmd,base,lower,upper,travel,velocity,
                                    sample.acceleration,sample.ceiling);
            if (reason) {
                sample.reason=reason;
                sample.output_check=1;
                sample.velocity=velocity;
                sample.proposed=target_cmd;
                snapshot(sample);
                break;
            }
            cmd=target_cmd;
            int64_t row[]={n,now-first,cmd,actual,speed,status,display,fault,ds.working_counter,now-next};
            if (!emit_sample(wave,row)) reason=18;
            if (++n==args[5]) {
                if (speed || llabs(cmd-actual)>following) reason=19;
                state=STOP;
            }
            break;
        }
        case STOP:
            if (kind==1) stopped=hold_rest(&stop_rest,idle,status,actual,previous_cw);
            else stopped=idle ? stopped+1 : 0;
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
        if (ecrt_domain_queue(d) || ecrt_master_send(m)<0) {
            previous_cw=-1;
            reason=21;
        } else previous_cw=control;
    }
}
