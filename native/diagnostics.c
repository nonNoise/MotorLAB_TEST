// Only the logger process touches the terminal. RT sends fixed-size snapshots.
#include "engine.h"
#include "drive_state.h"
#include <stdarg.h>
#include <stdio.h>
#include <signal.h>
#include <time.h>
#include <unistd.h>

struct event {
    struct timespec when;
    char text[384];
    struct snapshot sample;
};
static int channel=-1;
struct snapshot *first_issue;

static const char *description(int code) {
    switch (code) {
    case 0: return "正常終了";
    case 10: return "停止要求・監視通信断・割り込み";
    case 11: return "周期超過";
    case 12: return "PDO通信・WKC・リンク異常";
    case 13: return "ドライブ異常";
    case 14: return "モード・位置・速度・偏差の範囲外";
    case 15: return "起動タイムアウト";
    case 16: return "目標位置範囲外";
    case 17: return "状態遷移異常";
    case 18: return "波形送信失敗";
    case 19: return "静止条件不成立または終端偏差超過";
    case 20: return "DC同期要求失敗";
    case 21: return "送信失敗";
    case 64: return "引数不正";
    case 65: return "PDO登録失敗";
    case 66: return "マスター取得・機器識別失敗";
    case 67: return "PDO/DC/SDO設定失敗";
    case 68: return "マスター有効化失敗";
    case 69: return "RT設定・メモリ固定・ドメイン取得失敗";
    case 70: return "停止確認タイムアウト";
    case 72: return "SCHED_FIFO priority=50 設定失敗";
    case 73: return "mlockall メモリ固定失敗";
    default: return "ワーカー異常終了";
    }
}

static void show(const struct event *e) {
    char stamp[32];
    struct tm t;
    localtime_r(&e->when.tv_sec,&t);
    strftime(stamp,sizeof stamp,"%H:%M:%S",&t);
    fprintf(stderr,"%s.%03ld ",stamp,e->when.tv_nsec/1000000);
    if (e->text[0]) {fprintf(stderr,"%s\n",e->text);return;}
    const struct snapshot *s=&e->sample;
    static const char *names[]={"WAIT","READY","SWITCH","ENABLE","RECORD","STOP"};
    fprintf(stderr,"[%s] link=%d slaves=%u online=%d AL=0x%02x OP=%d WKC=%u complete=%d "
        "SW=0x%04x mode=%d fault=0x%04x pos=%d speed=%d late=%lldus samples=%d/%d",
        names[s->phase],s->link,s->slaves,s->online,s->al,s->op,s->wkc,s->complete,
        s->status,s->mode,s->fault,s->pos,s->speed,s->late_us,s->count,s->total);
    if (s->previous_cw>=0) fprintf(stderr," prevCW=0x%04x",(unsigned)s->previous_cw);
    if (s->good)
        fprintf(stderr," drive=%s voltage_bit=%u",
            drive_fault(s->status)?"Fault":
            (s->status&0x4f)==0x0f?"FaultReactionActive":
            switch_on_disabled(s->status)?"SwitchOnDisabled":
            ready_to_switch_on(s->status)?"ReadyToSwitchOn":
            (s->status&0x6f)==0x23?"SwitchedOn":
            (s->status&0x6f)==0x27?"OperationEnabled":"Other",(s->status>>4)&1u);
    if (s->good && (s->status&8) && !s->fault)
        fprintf(stderr," 6041.bit3=1 / 603F詳細コードなし・本体アラーム表示を確認");
    if (s->phase==WAIT || s->phase==STOP)
        fprintf(stderr," stable=%d/100 条件=%s",s->stable,
            !s->good?"通信未確立":(s->fault || (s->status&8))?"異常あり":!s->idle_state?"開始・停止条件の状態待ち":
            s->mode!=8?"mode=8待ち":s->speed?"速度ゼロ待ち":"連続確認中");
    if (s->reason==14 && s->phase!=STOP) {
        if (s->output_check)
            fprintf(stderr," [OUTPUT] accel=%.6g/%.6g step=%lld/%lld",
                s->acceleration,s->ceiling,(long long)(s->proposed-s->command),(s->velocity+999LL)/1000);
        else
            fprintf(stderr," [INPUT] mode=%d/%d travel=%lld/%d speed=%d/%d following=%lld/%d",
                s->mode,s->required_mode,(long long)(s->pos-s->base),s->travel,s->speed,s->velocity,
                (long long)(s->command-s->pos),s->following);
    }
    if (s->reason) fprintf(stderr," reason=%d %s",s->reason,description(s->reason));
    fputc('\n',stderr);
}

int start_logger(void) {
    int pair[2];
    if (socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair)) return -1;
    pid_t pid=fork();
    if (pid<0) {close(pair[0]);close(pair[1]);return -1;}
    if (!pid) {
        close(pair[0]);
        signal(SIGINT,SIG_IGN);
        struct event e;
        while (recv(pair[1],&e,sizeof e,0)==sizeof e) show(&e);
        _exit(0);
    }
    close(pair[1]);
    channel=pair[0];
    return 0;
}
static void publish(struct event *e) {
    clock_gettime(CLOCK_REALTIME,&e->when);
    send(channel,e,sizeof *e,MSG_DONTWAIT|MSG_NOSIGNAL);
}
void diagnostic(const char *fmt,...) {
    struct event e={0};
    va_list ap;
    va_start(ap,fmt);
    vsnprintf(e.text,sizeof e.text,fmt,ap);
    va_end(ap);
    publish(&e);
}
void snapshot(struct snapshot s) {
    // Worker alone writes. Parent inspects the shared snapshot after waitpid.
    if (s.reason && first_issue && !first_issue->reason) *first_issue=s;
    struct event e={.sample=s};
    publish(&e);
}
void result_log(int status) {
    if (first_issue && first_issue->reason)
        diagnostic("[FIRST] reason=%d %s SW=0x%04x 603F=0x%04x samples=%d",
                   first_issue->reason,description(first_issue->reason),first_issue->status,
                   first_issue->fault,first_issue->count);
    diagnostic("[RESULT] exit=%d %s%s",status,description(status),
        status>=64?" / 停止未確認":"");
}
