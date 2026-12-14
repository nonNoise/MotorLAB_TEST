#include <stdint.h>
#include <sys/socket.h>
#ifdef MOCK_ENGINE
#define BACKEND "mock"
#else
#define BACKEND "igh"
#endif
#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "IPC v1 currently requires a little endian host"
#endif
int run_engine(const int args[5],int monitor,int wave);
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
