#include <stdint.h>
#include "excitation.h"
#include <sys/socket.h>
#ifdef MOCK_ENGINE
#define BACKEND "mock"
#else
#define BACKEND "igh"
#endif
#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "IPC v1 currently requires a little endian host"
#endif
struct hold_guard { int32_t center; uint32_t serial; };
int run_engine(const int args[6],int monitor,int wave,const struct excitation *signal_plan,const struct hold_guard *guard);
static inline int emit_sample(int fd,const int64_t row[10]) {
    struct {
        char magic[4];
        uint16_t version,type;
        uint32_t size,seq;
        int64_t values[10];
    } frame={"MLAB",1,1,80,(uint32_t)row[0],{0}};
    _Static_assert(sizeof frame==96,"frame layout");
    for (int i=0;i<10;i++) frame.values[i]=row[i];
    return send(fd,&frame,sizeof frame,MSG_DONTWAIT|MSG_NOSIGNAL)==sizeof frame;
}

#include "drive_state.h"
struct snapshot {
    enum phase phase;
    unsigned slaves,al,wkc,status,fault;
    int previous_cw,link,online,op,complete,mode,pos,speed,count,total,stable,good,idle_state,reason;
    int required_mode,travel,velocity,following,output_check;
    int64_t base,command,proposed;
    double acceleration,ceiling;
    long long late_us;
};
#include "stop_trace.h"
extern struct stop_trace *stop_trace;
extern struct snapshot *first_issue;
int start_logger(void);
void diagnostic(const char *fmt,...) __attribute__((format(printf,1,2)));
void snapshot(struct snapshot s);
void result_log(int status);
