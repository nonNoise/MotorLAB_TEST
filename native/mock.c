// Protocol test only. No IgH linkage or hardware access.
#include "engine.h"
#include <poll.h>
#include <unistd.h>

int run_engine(const int args[6],int monitor,int wave,const struct excitation *signal_plan,const struct hold_guard *guard) {
    if (guard && guard->center!=7) return 16;
    static int32_t signal_data[MAX_POINTS];
    if (signal_plan && !compile_signal(signal_plan,args[5],args[2],args[3],args[4],signal_data)) return 64;
    struct pollfd p={.fd=monitor,.events=POLLIN};
    diagnostic("[MOCK] simulated samples only");
    snapshot((struct snapshot){.phase=RECORD,.total=args[5],.status=64,.mode=8,.wkc=3,.complete=1});
    for (int i=0;i<args[5];i++) {
        if (i%100==0) {
            char c;
            if (poll(&p,1,500)<=0 || read(monitor,&c,1)!=1) return 10;
        }
        int64_t row[]={i,i*1000000LL,7+signal_data[i],7+signal_data[i],0,args[0]?39:64,8,0,3,5};
        if (!emit_sample(wave,row)) return 18;
        usleep(200);
    }
    return 0;
}
