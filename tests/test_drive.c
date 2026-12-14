#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include "../native/drive_state.h"

int main(void) {
    // Replay the CM4 trace: PREOP with no working counter, then OP / 0x0231.
    int stable=0;
    for (int i=0;i<6000;i++) assert(!idle_sample(0,0,0,0,0,0));
    for (int i=0;i<100;i++) stable+=idle_sample(0,0x0231,1,8,0,0);
    assert(stable==100);
    for (int i=0;i<4000;i++) assert(idle_state(0,0x0231));
    for (int i=0;i<100;i++) assert(idle_sample(0,0x0231,1,8,0,0));
    assert(!idle_sample(0,0x0231,0,8,0,0));
    assert(!idle_sample(0,0x0231,1,1,0,0));
    assert(!idle_sample(0,0x0231,1,8,1,0));
    assert(!idle_sample(0,0x0231,1,8,0,-1));
    for (unsigned sw=0;sw<=0xffff;sw++) {
        assert(idle_state(1,sw)==((sw&0x4f)==0x40));
        assert(idle_state(2,sw)==((sw&0x4f)==0x40));
        if (idle_state(0,sw)) assert(!(sw&0x0e)); // no switched-on, enable or fault bits
    }
    assert(!idle_state(0,0x0233));
    assert(!idle_state(0,0x0237));
    assert(!idle_state(0,0x0239));
    assert(!idle_state(0,0x0007));
    puts("drive: 0x0231 trace predicates and all statusword masks passed");
}
