#pragma once
#include <math.h>
#include <stdlib.h>
#include <stdint.h>
#include <limits.h>

// Single-axis 1 ms adapter. Compile a relative trajectory before requesting IgH.
enum shape { HOLD, STEP, RAMP, SINE, CHIRP, TRIANGLE };
enum { MAX_POINTS=60000 };
struct excitation {
    int shape,pre,duration,post,rise,amplitude,rate,f0_mhz,f1_mhz,cycles;
    int lower,upper,accel;
    uint32_t serial;
    int feedback_peak;
};
static inline double ramp_distance(double t,double d,double r) {
    if (t<r) return t*t/(2*r);
    if (t>d-r) return d-r-(d-t)*(d-t)/(2*r);
    return t-r/2;
}
static inline double signal_value(const struct excitation *s,int tick) {
    if (tick<=s->pre || s->shape==HOLD) return 0;
    double t=(tick-s->pre)*.001,d=s->duration*.001,r=s->rise*.001;
    double a=s->amplitude,pi=acos(-1.0);
    if (t>d) t=d;
    switch(s->shape) {
    case STEP: {
        double x=fmin(t/r,1.0);
        return a*x*x*(3-2*x);
    }
    case RAMP: return s->rate*ramp_distance(t,d,r);
    case TRIANGLE: {
        double h=d/(2*s->cycles);
        if (t>=d) return 0;
        double x=fmod(t,2*h);
        return a*ramp_distance(x>h?2*h-x:x,h,r)/(h-r);
    }
    case SINE: case CHIRP: {
        if (t>=d) return 0;
        double f=s->f0_mhz*.001,k=(s->f1_mhz-s->f0_mhz)*.001/d;
        double edge=fmin(t,d-t);
        double window=edge<r?.5*(1-cos(pi*edge/r)):1;
        return a*window*sin(2*pi*t*(f+.5*k*t));
    }
    default: return 0;
    }
}
static inline int compile_signal(const struct excitation *s,int count,int travel,int velocity,
                                  int following,int32_t *out) {
    if (s->shape<HOLD || s->shape>TRIANGLE || s->pre<1 || s->post<1 || s->rise<1 ||
        s->duration<2LL*s->rise || (int64_t)s->pre+s->duration+s->post!=count ||
        count>MAX_POINTS || s->cycles<1 || s->cycles>count ||
        s->lower>=s->upper || s->accel<=0 || travel<=0 || velocity<=0 || following<=0) return 0;
    if (s->shape==TRIANGLE && 4LL*s->rise*s->cycles>s->duration) return 0;
    if ((s->shape==SINE || s->shape==CHIRP) &&
        (s->f0_mhz<1 || s->f1_mhz<1 || s->f0_mhz>=500000 || s->f1_mhz>=500000 ||
         (s->shape==SINE && s->f0_mhz!=s->f1_mhz))) return 0;
    double prev=0,v=0;
    int moved=0;
    for (int i=0;i<count;i++) {
        double x=signal_value(s,i),dv=(x-prev)*1000;
        if (!isfinite(x) || fabs(x)>=travel || fabs(dv)>velocity+1e-6 ||
            fabs(dv-v)*1000>s->accel+1e-3) return 0;
        int64_t q=llround(x);
        if (llabs(q)>=travel || (i && llabs(q-out[i-1])> (velocity+999LL)/1000)) return 0;
        out[i]=(int32_t)q;
        moved|=q!=0;
        prev=x;
        v=dv;
    }
    return s->shape==HOLD || moved;
}
