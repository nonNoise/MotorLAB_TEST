#include "../native/supervisor.h"
#include <assert.h>

int main(void) {
    struct safety_input ok={.active=1,.watchdog=1,.valid=1,.mode=8,.required_mode=8,
        .status=39,.travel=10,.velocity=20,.following=2,.lower=-30,.upper=30};
    assert(!supervise_cycle(ok));
    struct safety_input x;
#define TRIP(member,value,code) x=ok; x.member=value; assert(supervise_cycle(x)==code)
    TRIP(watchdog,0,10);
    TRIP(late,1,11);
    TRIP(valid,0,12);
    TRIP(status,8,13);
    TRIP(status,0x0208,13);
    TRIP(fault,1,13);
    TRIP(mode,0,14);
    TRIP(actual,31,16);
    TRIP(actual,-11,14);
    TRIP(speed,INT32_MIN,14);
    TRIP(command,3,14);
    assert(!supervise_output(1,0,0,-10,10,3,100,6,6));
    assert(supervise_output(1,0,0,-10,10,3,100,NAN,6)==14);
    assert(supervise_output(1,0,0,-10,10,3,100,-7,6)==14);
    assert(supervise_output(2,0,0,-10,10,3,100,1,6)==14);
    assert(supervise_output(3,2,0,-10,10,3,100,1,6)==16);
    return 0;
}
