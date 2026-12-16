#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include "../native/drive_state.h"

int main(void) {
    // Replay the CM4 trace: PREOP with no working counter, then OP / 0x0231.
    for (int i=0;i<=4001;i++) {
        assert(valid_samples(1,i)==(i==500 || i==1000 || i==2000 || i==4000));
        assert(valid_samples(0,i)==(i==4000));
        assert(valid_samples(2,i)==(i==4000));
    }
    assert(hold_limit(1000,500)==125);
    assert(hold_limit(31,1000)==7);
    assert(hold_limit(31,2000)==15);
    assert(hold_limit(1,500)==1);
    assert(hold_limit(2147483647,4000)==2147483647);
    assert(drive_fault(0x0208));
    assert(!drive_fault(0x0231));
    // Fault reset: rising edge on bit 7, then release, then edge again.
    assert(fault_reset_control(0x0208,0)==0x80);
    assert(fault_reset_control(0x0208,0x80)==0);
    assert(fault_reset_control(0x0208,-1)==0x80);
    assert(fault_reset_control(0x0231,0x80)==0);
    assert(!idle_sample(0,0x0208,1,8,0,0));
    int stable=0;
    for (int i=0;i<6000;i++) assert(!idle_sample(0,0,0,0,0,0));
    for (int i=0;i<100;i++) stable+=idle_sample(0,0x0231,1,8,0,0);
    assert(stable==100);
    for (int i=0;i<4000;i++) assert(idle_state(0,0x0231));
    for (int i=0;i<100;i++) assert(idle_sample(0,0x0231,1,8,0,0));
    assert(!idle_sample(0,0x0231,0,8,0,0));
    assert(!idle_sample(0,0x0231,1,1,0,0));
    assert(idle_sample(0,0x0231,1,8,1,0)); // 603Fh no longer blocks
    assert(!idle_sample(0,0x0231,1,8,0,-1));
    // Hold test: stationary Ready to switch on, then delayed drive feedback.
    struct rest_window start={0},stop={0};
    for (int i=0;i<100;i++)
        assert(hold_rest(&start,idle_sample(1,0x0231,1,8,0,0),0x0231,-3003,0)==i+1);
    enum phase phase=READY;
    assert(enable_step(&phase,1,0x0231,0)==6 && phase==SWITCH);
    assert(enable_step(&phase,1,0x0231,6)==7 && phase==SWITCH);
    assert(enable_step(&phase,1,0x0233,7)==7 && phase==ENABLE);
    assert(enable_step(&phase,1,0x0233,7)==15 && phase==ENABLE);
    assert(enable_step(&phase,1,0x0237,15)==15 && phase==RECORD);
    phase=SWITCH;
    assert(enable_step(&phase,1,0x0233,6)<0);
    phase=ENABLE;
    assert(enable_step(&phase,1,0x0237,7)<0);
    assert(enable_step(&phase,1,0x0239,15)<0);
    for (int i=0;i<100;i++) assert(!hold_rest(&stop,1,0x0231,0,2));
    assert(!hold_rest(&stop,1,0x0237,0,0));
    assert(hold_rest(&stop,1,0x0231,0,0)==1);
    assert(hold_rest(&stop,1,0x0231,1,0)==1);
    assert(hold_rest(&stop,1,0x0240,1,0)==1);
    assert(!hold_rest(&stop,0,0x0231,0,0));
    for (int i=0;i<100;i++) assert(hold_rest(&stop,1,0x0231,0,0)==i+1);
    for (unsigned sw=0;sw<=0xffff;sw++) {
        assert(idle_state(1,sw)==((sw&0x4f)==0x40 || (sw&0x6f)==0x21));
        assert(idle_state(2,sw)==((sw&0x4f)==0x40));
        if (idle_state(0,sw)) assert(!(sw&0x0e)); // no switched-on, enable or fault bits
    }
    assert(!idle_state(0,0x0233));
    assert(!idle_state(0,0x0237));
    assert(!idle_state(0,0x0239));
    assert(!idle_state(0,0x0007));
    puts("drive: 0x0231 trace predicates and all statusword masks passed");
}
