#include "../native/excitation.h"
#undef NDEBUG
#include <assert.h>
#include <stdio.h>
int main(void) {
    int32_t out[1600];
    struct excitation p={.pre=100,.duration=1200,.post=300,.rise=100,.amplitude=50,
        .rate=100,.cycles=2,.lower=-500,.upper=500,.accel=1000000};
    for (int shape=HOLD;shape<=TRIANGLE;shape++) {
        p.shape=shape;
        p.f0_mhz=3000;
        p.f1_mhz=shape==CHIRP?5000:3000;
        assert(compile_signal(&p,1600,200,20000,8,out));
        assert(out[0]==0 && out[99]==0 && out[1599]==out[1300]);
        if (shape==RAMP) assert(out[1599]==110);
        if (shape==TRIANGLE) assert(out[400]==50 && out[700]==0);
        if (shape==STEP) assert(out[1599]==50);
        // Limiter removed: travel/velocity no longer reject a signal.
        if (shape!=HOLD) {
            assert(compile_signal(&p,1600,200,1,8,out));
            assert(compile_signal(&p,1600,1,20000,8,out));
        }
    }
    p.accel=1;
    assert(compile_signal(&p,1600,200,20000,8,out));
    p.rise=0;
    assert(!compile_signal(&p,1600,200,20000,8,out));
    static int32_t profile[MAX_POINTS];
    const int rates[]={3,4,6,9,13,19,28,29};
    for (unsigned k=0;k<sizeof rates/sizeof rates[0];k++) {
        int rate=rates[k],window=(25000+rate-1)/rate;
        struct excitation stage={.shape=RAMP,.rate=rate,.pre=1000,.post=1000,
            .duration=2000+3*window,.rise=1000,.lower=-2577,.upper=2577,.accel=36,.cycles=1};
        int count=stage.duration+2000;
        assert(compile_signal(&stage,count,109,rate>12?rate:12,3,profile));
        assert(compile_signal(&stage,count,109,rate-1,3,profile));
    }
    puts("six signal shapes and AUTO ramp preflight passed");
}
