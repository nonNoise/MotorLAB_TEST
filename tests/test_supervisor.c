#include "../native/supervisor.h"
#include <assert.h>
#include "../native/stop_trace.h"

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
    x=ok;
    x.actual=2; x.command=3; x.speed=625;
    x.velocity=feedback_ceiling(12,0,1,1461,1000,2000);
    assert(supervise_cycle(x)==14);
    assert(feedback_ceiling(12,100,0,1461,1000,2000)==12);
    assert(feedback_ceiling(12,100,1,999,1000,2000)==12);
    assert(feedback_ceiling(12,100,1,3000,1000,2000)==12);
    x.velocity=feedback_ceiling(12,100,1,1461,1000,2000);
    assert(x.velocity==100 && supervise_cycle(x)==14);
    x.speed=50;
    assert(!supervise_cycle(x));
    x.actual=7;
    assert(supervise_cycle(x)==14);
    TRIP(actual,31,16);
    TRIP(actual,-11,14);
    TRIP(speed,INT32_MIN,14);
    TRIP(command,3,14);
    assert(!supervise_output(1,0,0,-10,10,3,100,6,6));
    assert(supervise_output(1,0,0,-10,10,3,100,NAN,6)==14);
    assert(supervise_output(1,0,0,-10,10,3,100,-7,6)==14);
    assert(supervise_output(2,0,0,-10,10,3,100,1,6)==14);
    assert(supervise_output(3,2,0,-10,10,3,100,1,6)==16);
    struct stop_trace t={0};
    for (int i=0;i<300;i++)
        record_stop(&t,7000000LL+i*1000000LL,i!=4,2,i<2?625:0,0x1237,i?2:15);
    assert(t.count==TRACE_CAPACITY && t.points[0].elapsed_ns==0);
    assert(t.points[1].speed==625 && t.points[2].speed==0 && !t.points[4].valid);
    assert(t.points[200].elapsed_ns==200000000);
    return 0;
}
