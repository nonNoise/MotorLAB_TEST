// Startup only. No domain, PDO, SDO or drive commands.
#define _GNU_SOURCE
#ifndef STARTUP_TEST
#include <ecrt.h>
#include <stdio.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>
#include <errno.h>
#include "startup.h"

static int command(const char *state) {
    pid_t pid=fork();
    if (pid<0) {perror("fork");return -1;}
    if (!pid) {
        if (state)
            execlp("timeout","timeout","-k","1","3","ethercat","states","-m","0","-p","0",state,(char *)NULL);
        else {
            dup2(STDERR_FILENO,STDOUT_FILENO);
            execlp("timeout","timeout","-k","1","3","ethercat","reg_read","-m","0","-p","0",
                   "-t","uint16","0x0134",(char *)NULL);
        }
        perror("timeout / ethercat");
        _exit(127);
    }
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return -1;
    return WIFEXITED(status)?WEXITSTATUS(status):-1;
}

#endif

static int inspect(ec_master_t *master, ec_slave_info_t *slave) {
    ec_master_info_t info;
    if (ecrt_master(master,&info) || !info.link_up || info.scan_busy ||
        info.slave_count!=1 || ecrt_master_get_slave(master,0,slave)) {
        fprintf(stderr,"[BOOT] Master 0: link / scan / slave count を確認してください。\n");
        return -1;
    }
    if (!matches(slave->vendor_id,slave->product_code,slave->revision_number)) {
        fprintf(stderr,"[BOOT] 機種モデル不一致。状態変更を中止します。\n");
        return -1;
    }
    return 0;
}

static void report(const ec_slave_info_t *s) {
    fprintf(stderr,"[BOOT] Master 0 / Slave 0 serial=%u AL=0x%02x Flag %c\n",
            s->serial_number,(unsigned)s->al_state,s->error_flag?'E':'+');
}

static int prepare(ec_master_t *m, const volatile sig_atomic_t *quit) {
    ec_slave_info_t s;
    if (inspect(m,&s)) return -1;
    report(&s);
    enum action plan=startup_plan(s.al_state,s.error_flag);
    if (plan==UNCHANGED) return 0;
    if (plan==REFUSE || *quit) return -1;
    uint32_t serial=s.serial_number;
    if (plan==RECOVER) {
        fprintf(stderr,"[BOOT] AL Status Code (0x0134) before recovery:\n");
        if (command(NULL)) fprintf(stderr,"[BOOT] AL Status Code 読取失敗\n");
    }
    if (*quit || inspect(m,&s) || s.serial_number!=serial) return -1;
    if (s.al_state==EC_AL_STATE_PREOP && !s.error_flag) {report(&s);return 0;}
    if (startup_plan(s.al_state,s.error_flag)!=plan) return -1;
    if (ecrt_master_reserve(m)) {
        fprintf(stderr,"[BOOT] Master 0 を確保できません。\n");
        return -1;
    }
    const char *states[]={"INIT","PREOP"};
    for (int i=plan==RECOVER?0:1;i<2;i++) {
        if (*quit || inspect(m,&s) || s.serial_number!=serial) return -1;
        if (s.al_state==EC_AL_STATE_PREOP && !s.error_flag) {
            // Reserving the master may already have requested PREOP.
            i=1;
        } else if (i!=0 || s.al_state!=EC_AL_STATE_INIT || s.error_flag) {
            if (!can_request(i,s.al_state,s.error_flag)) {report(&s);return -1;}
            fprintf(stderr,"[BOOT] request %s\n",states[i]);
            if (command(states[i])) return -1;
        }
        int stable=0;
        for (int j=0;j<100 && !*quit;j++) {
            usleep(50000);
            if (inspect(m,&s) || s.serial_number!=serial) return -1;
            if (s.al_state==(i==0?EC_AL_STATE_INIT:EC_AL_STATE_PREOP) && !s.error_flag)
                stable++;
            else stable=0;
            if (stable>=3) break;
        }
        report(&s);
        if (*quit || stable<3) return -1;
    }
    return 0;
}

// Wait until the slave reports the given AL state without error, 3 polls in a row.
static int settle(ec_master_t *m,const volatile sig_atomic_t *quit,uint32_t serial,unsigned state) {
    ec_slave_info_t s;
    int stable=0;
    for (int j=0;j<100 && !*quit;j++) {
        usleep(50000);
        if (inspect(m,&s) || s.serial_number!=serial) return -1;
        if ((unsigned)s.al_state==state && !s.error_flag) stable++;
        else stable=0;
        if (stable>=3) return 0;
    }
    return -1;
}

static int cycle(ec_master_t *m,const volatile sig_atomic_t *quit) {
    ec_slave_info_t s;
    if (inspect(m,&s)) return -1;
    report(&s);
    uint32_t serial=s.serial_number;
    fprintf(stderr,"[RESET] AL Status Code (0x0134) before reset:\n");
    if (command(NULL)) fprintf(stderr,"[RESET] AL Status Code 読取失敗\n");
    if (ecrt_master_reserve(m)) {
        fprintf(stderr,"[RESET] Master 0 を確保できません。\n");
        return -1;
    }
    // INIT may be left immediately by the master; continue to PREOP either way.
    fprintf(stderr,"[RESET] request INIT\n");
    if (command("INIT") || settle(m,quit,serial,EC_AL_STATE_INIT))
        fprintf(stderr,"[RESET] INIT 未確認。PREOPへ進みます\n");
    if (*quit) return -1;
    fprintf(stderr,"[RESET] request PREOP\n");
    int rc=(command("PREOP") || settle(m,quit,serial,EC_AL_STATE_PREOP)) ? -1 : 0;
    if (!inspect(m,&s)) report(&s);
    return rc;
}

int slave_reset(const volatile sig_atomic_t *quit) {
    ec_master_t *m=ecrt_open_master(0);
    if (!m) return -1;
    int rc=cycle(m,quit);
    ecrt_release_master(m);
    return rc;
}

int startup(const volatile sig_atomic_t *quit) {
    fprintf(stderr,"[BOOT] " PROFILE_ID " 通信初期化 / 自動励磁なし\n");
    ec_master_t *m=ecrt_open_master(0);
    if (!m) return -1;
    int rc=prepare(m,quit);
    ecrt_release_master(m);
    return rc;
}
