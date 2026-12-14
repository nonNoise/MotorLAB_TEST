// Linux-only supervisor. No EtherCAT calls in the control plane.
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <jansson.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "engine.h"
#include "model_config.h"
#ifndef MOCK_ENGINE
#include "startup.h"
#endif

struct stop_trace *stop_trace;
static volatile sig_atomic_t quitting;
static void quit(int sig) { (void)sig; quitting=1; }
static long long millis(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return 1000LL*t.tv_sec+t.tv_nsec/1000000;
}
static int reply(int fd,const char *id,const char *code,int status) {
    json_t *obj=json_pack("{s:i,s:s,s:b,s:s,s:s,s:{s:i,s:s,s:s,s:i}}",
        "version",1,"request_id",id,"ok",!strcmp(code,"OK"),"code",code,
        "message",code,"data","exit_code",status,"backend",BACKEND,"model_hash",MODEL_HASH,"supervisor",1);
    if (!obj) return -1;
    json_object_set_new(json_object_get(obj,"data"),"feedback_guard",json_integer(1));
    if (status>=0 && first_issue->reason) {
        const struct snapshot *s=first_issue;
        json_t *detail=json_pack("{s:i,s:i,s:i,s:i,s:i,s:i,s:i}",
            "reason",s->reason,"statusword",(int)s->status,"error_code",s->fault,
            "samples",s->count,"valid",s->good,"position",s->pos,"speed",s->speed);
        if (detail && s->reason==14) {
            json_object_set_new(detail,"velocity_limit",json_integer(s->velocity));
            json_object_set_new(detail,"mode",json_integer(s->mode));
            json_object_set_new(detail,"required_mode",json_integer(s->required_mode));
            json_object_set_new(detail,"base",json_integer(s->base));
            json_object_set_new(detail,"command",json_integer(s->command));
            json_object_set_new(detail,"output_check",json_boolean(s->output_check));
            // Serialize only after waitpid. Keep the regular wave stream unchanged.
            if (stop_trace->count) {
                json_t *rows=json_array();
                for (unsigned i=0;i<stop_trace->count && i<TRACE_CAPACITY;i++) {
                    const struct stop_point *p=&stop_trace->points[i];
                    json_array_append_new(rows,json_pack("[I,i,i,i,i,i]",(json_int_t)p->elapsed_ns,
                        p->valid,p->position,p->speed,p->status,p->previous_cw));
                }
                json_object_set_new(detail,"stop_trace",rows);
            }
            if (s->output_check) {
                json_object_set_new(detail,"proposed",json_integer(s->proposed));
                json_object_set_new(detail,"acceleration",isfinite(s->acceleration)?json_real(s->acceleration):json_null());
                json_object_set_new(detail,"ceiling",json_real(s->ceiling));
            }
        }
        if (detail) json_object_set_new(json_object_get(obj,"data"),"first_issue",detail);
    }
    char *body=json_dumps(obj,JSON_COMPACT);
    json_decref(obj);
    if (!body) return -1;
    size_t n=strlen(body);
    uint32_t size=htonl(n);
    struct iovec iov[]={{&size,4},{body,n}};
    ssize_t sent=writev(fd,iov,2);
    free(body);
    return sent==(ssize_t)n+4 ? 0 : -1;
}
static json_t *receive_request(int fd,int *wave) {
    char buf[65540];
    union { struct cmsghdr align; char data[CMSG_SPACE(sizeof(int))]; } anc;
    struct iovec io={buf,sizeof buf};
    struct msghdr msg={.msg_iov=&io,.msg_iovlen=1,.msg_control=anc.data,.msg_controllen=sizeof anc};
    ssize_t n=recvmsg(fd,&msg,MSG_CMSG_CLOEXEC);
    if (n<=0) return NULL;
    struct cmsghdr *c=CMSG_FIRSTHDR(&msg);
    if (c && c->cmsg_level==SOL_SOCKET && c->cmsg_type==SCM_RIGHTS) {
        size_t bytes=c->cmsg_len-CMSG_LEN(0);
        if (bytes!=sizeof(int)) {
            for (size_t i=0;i<bytes/sizeof(int);i++) close(((int*)CMSG_DATA(c))[i]);
            return NULL;
        }
        memcpy(wave,CMSG_DATA(c),sizeof(int));
    }
    uint32_t size;
    if (n<=4 || msg.msg_flags&(MSG_TRUNC|MSG_CTRUNC)) return NULL;
    memcpy(&size,buf,4);
    if (ntohl(size)!=(unsigned)n-4) return NULL;
    return json_loadb(buf+4,n-4,JSON_REJECT_DUPLICATES,NULL);
}
static int valid_id(const char *s) {
    return s && *s && strlen(s)<=64 &&
        strspn(s,"0123456789abcdefABCDEF-_")==strlen(s);
}
static int parse_signal(json_t *payload,struct excitation *s,int a[6],json_t *motion,int initial) {
    const char *path=getenv("MOTORLAB_DEVICE_PROFILE");
    json_t *o=json_object_get(payload,"signal");
    if ((!path && !motion) || a[0]!=2 || !json_is_object(o) ||
        !json_is_true(json_object_get(payload,"motion_confirmed"))) return 0;
    const char *keys[]={"shape","pre","duration","post","rise","amplitude","rate",
                        "f0_mhz","f1_mhz","cycles","lower","upper","accel"};
    int *dest[]={&s->shape,&s->pre,&s->duration,&s->post,&s->rise,&s->amplitude,&s->rate,
                 &s->f0_mhz,&s->f1_mhz,&s->cycles,&s->lower,&s->upper,&s->accel};
    for (size_t i=0;i<sizeof keys/sizeof keys[0];i++) {
        json_t *v=json_object_get(o,keys[i]);
        if (!json_is_integer(v) || json_integer_value(v)<-INT_MAX || json_integer_value(v)>INT_MAX) return 0;
        *dest[i]=(int)json_integer_value(v);
    }
    json_t *serial=json_object_get(o,"serial");
    if (!json_is_integer(serial) || json_integer_value(serial)<0 || json_integer_value(serial)>UINT32_MAX) return 0;
    s->serial=(uint32_t)json_integer_value(serial);
    int64_t total=(int64_t)s->pre+s->duration+s->post;
    if (total<1 || total>MAX_POINTS) return 0;
    if (initial && (s->shape!=STEP || s->amplitude!=a[1] || s->pre!=1000 || s->duration!=2000 ||
                    s->post!=1000 || s->rise!=1000 || s->accel<6LL*abs(a[1]))) return 0;
    if (motion && (!json_is_integer(json_object_get(motion,"serial")) ||
                   json_integer_value(json_object_get(motion,"serial"))!=s->serial)) return 0;
    json_t *p=motion?json_incref(motion):json_load_file(path,JSON_REJECT_DUPLICATES,NULL);
    if (!p) return 0;
    json_t *peak=json_object_get(p,"feedback_peak_pps");
    if (peak) {
        if (!motion || !json_is_true(json_object_get(payload,"feedback_confirmed")) ||
            !json_is_integer(peak) || json_integer_value(peak)<a[3] || json_integer_value(peak)>INT_MAX) {
            json_decref(p);
            return 0;
        }
        s->feedback_peak=(int)json_integer_value(peak);
    }
    int ok=(initial || json_is_true(json_object_get(p,"allow_characterization"))) &&
        json_is_integer(json_object_get(p,"min_position_pulses")) &&
        json_is_integer(json_object_get(p,"max_position_pulses")) &&
        json_integer_value(json_object_get(p,"min_position_pulses"))==s->lower &&
        json_integer_value(json_object_get(p,"max_position_pulses"))==s->upper &&
        json_integer_value(json_object_get(p,"max_acceleration_pps2"))==s->accel &&
        json_integer_value(json_object_get(p,"pulses_per_rev"))==json_integer_value(json_object_get(o,"resolution")) &&
        json_integer_value(json_object_get(p,"max_travel_pulses"))==a[2] &&
        json_integer_value(json_object_get(p,"max_velocity_pps"))==a[3] &&
        json_integer_value(json_object_get(p,"max_following_pulses"))==a[4] &&
        json_is_true(json_object_get(p,"allow_enable"));
    json_decref(p);
    a[5]=(int)total;
    return ok;
}
static const char *config_error(json_t *args,int a[6],int session_hold,json_t *profile,json_t *motion) {
    size_t n=json_array_size(args);
    if (n!=5 && n!=6) return "CONFIG_ARGS";
    a[5]=4000;
    for (size_t i=0;i<n;i++) {
        json_t *v=json_array_get(args,i);
        if (!json_is_integer(v) || json_integer_value(v)>INT_MAX || json_integer_value(v)< -INT_MAX) return "CONFIG_ARGS";
        a[i]=(int)json_integer_value(v);
    }
    if ((n==6)!=(a[0]==1) || !valid_samples(a[0],a[5])) return "CONFIG_ARGS";
    if (motion) {
        if (session_hold || profile || a[0]!=2 || !json_is_object(motion) ||
            !json_is_true(json_object_get(motion,"allow_motion")) ||
            !json_is_boolean(json_object_get(motion,"allow_characterization"))) return "CONFIG_CONFIRM";
        profile=motion;
    }
    if (session_hold || motion) {
        if (session_hold && (a[0]!=1 || a[1]!=0 || !json_is_object(profile))) return "CONFIG_HOLD";
        const char *model=json_string_value(json_object_get(profile,"model"));
        if (!model || strcmp(model,PROFILE_ID) ||
            json_integer_value(json_object_get(profile,"vendor_id"))!=VENDOR ||
            json_integer_value(json_object_get(profile,"product_code"))!=PRODUCT ||
            json_integer_value(json_object_get(profile,"revision"))!=MODEL_REVISION) return "CONFIG_IDENTITY";
        if (session_hold && (!json_is_boolean(json_object_get(profile,"staged_hold_limits")) ||
            !json_is_null(json_object_get(profile,"move_pulses")))) return "CONFIG_HOLD";
    } else if (profile) return "CONFIG_ARGS";
    if (a[0]==0) return !a[1] && a[2]==INT_MAX && a[3]==INT_MAX && a[4]==INT_MAX ? NULL : "CONFIG_ARGS";
    const char *path=getenv("MOTORLAB_DEVICE_PROFILE");
    if (a[0]!=1 && a[0]!=2) return "CONFIG_ARGS";
    if (motion && path && *path) {
        json_t *disk=json_load_file(path,JSON_REJECT_DUPLICATES,NULL);
        if (!disk) return "CONFIG_PROFILE_READ";
        int legacy=json_is_null(json_object_get(disk,"move_pulses")) &&
            json_is_true(json_object_get(disk,"allow_enable"));
        json_decref(disk);
        if (!legacy) return "CONFIG_MOVE";
    }
    if (!profile && (!path || !*path)) return "CONFIG_NO_PROFILE";
    json_t *p=profile?json_incref(profile):json_load_file(path,JSON_REJECT_DUPLICATES,NULL);
    if (!p) return "CONFIG_PROFILE_READ";
    const char *keys[]={"move_pulses","max_travel_pulses","max_velocity_pps","max_following_pulses"};
    const char *codes[]={"CONFIG_MOVE","CONFIG_TRAVEL","CONFIG_VELOCITY","CONFIG_FOLLOWING"};
    const char *error=NULL;
    json_int_t resolution=json_integer_value(json_object_get(p,"pulses_per_rev"));
    if (!json_is_true(json_object_get(p,"allow_enable"))) error="CONFIG_ENABLE";
    else if (resolution<COMMAND_MIN || resolution>COMMAND_MAX) error="CONFIG_RESOLUTION";
    for (int i=1;!error && i<5;i++) {
        if (i==1 && a[0]==1) {
            if (a[i]) error="CONFIG_MOVE";
            continue;
        }
        json_t *v=json_object_get(p,keys[i-1]);
        if (!json_is_integer(v) || json_integer_value(v)>INT_MAX || json_integer_value(v)<-INT_MAX) {
            error=codes[i-1];
            break;
        }
        int expected=(int)json_integer_value(v);
        if (i>1 && expected<=0) {error=codes[i-1];break;}
        if (a[0]==1 && json_is_true(json_object_get(p,"staged_hold_limits")))
            expected=hold_limit(expected,a[5]);
        if (expected!=a[i]) error=codes[i-1];
    }
    json_decref(p);
    if (error) return error;
    if (motion && (int64_t)abs(a[1])+a[4]>a[2]) return "CONFIG_RANGE";
    if (abs(a[1])>=a[2] || 2LL*abs(a[1])>a[3] || (a[0]==2 && !a[1])) return "CONFIG_RANGE";
    return NULL;
}

static void serve(int fd,int listener) {
    diagnostic("[IPC] 接続あり / HELLO待ち");
    *first_issue=(struct snapshot){0};
    *stop_trace=(struct stop_trace){0};
    int heartbeat=-1, status=-1, hello=0;
    pid_t pid=0;
    char session[65]={0},run[65]={0};
    long long deadline=millis()+2000;
    while (!quitting && millis()<deadline) {
        struct pollfd f={.fd=fd,.events=POLLIN};
        if (poll(&f,1,50)<0) break;
        if (!f.revents) continue;
        int wave=-1;
        json_t *req=receive_request(fd,&wave);
        const char *id=NULL,*cmd=NULL,*sid=NULL,*rid=NULL;
        json_t *payload=NULL;
        if (!req || json_unpack(req,"{s:s,s:s,s:s,s:s,s:o}","command",&cmd,
                "request_id",&id,"session_id",&sid,"run_id",&rid,"payload",&payload) ||
                !valid_id(id) || !valid_id(sid) || !valid_id(rid) || !json_is_object(payload) ||
                json_integer_value(json_object_get(req,"version"))!=1) {
            if (wave>=0) close(wave);
            json_decref(req);
            diagnostic("[IPC] BAD_REQUEST 不正な要求または接続断");
            reply(fd,"","BAD_REQUEST",-1);
            break;
        }
        const char *code="OK";
        if (!hello && !strcmp(cmd,"HELLO")) {
            strcpy(session,sid); strcpy(run,rid); hello=1;
            diagnostic("[HELLO] run=%s",run);
        } else if (!hello || strcmp(session,sid) || strcmp(run,rid)) code="SESSION";
        else if ((!strcmp(cmd,"START_RUN") || !strcmp(cmd,"START_SESSION_HOLD") || !strcmp(cmd,"START_SIGNAL") ||
                  !strcmp(cmd,"START_SESSION_MOVE") || !strcmp(cmd,"START_SESSION_SIGNAL")) && !pid && status<0) {
            int session_hold=!strcmp(cmd,"START_SESSION_HOLD");
            struct excitation plan={0};
            struct hold_guard hold_anchor={0};
            json_t *anchor=json_object_get(payload,"hold_guard");
            int initial=!strcmp(cmd,"START_SESSION_MOVE");
            int local_motion=initial || !strcmp(cmd,"START_SESSION_SIGNAL");
            json_t *motion=json_object_get(payload,"motion_profile");
            int extended=local_motion || !strcmp(cmd,"START_SIGNAL");
            int a[6],pipes[2],type=0;
            socklen_t len=sizeof type;
            if (wave<0 || getsockopt(wave,SOL_SOCKET,SO_TYPE,&type,&len) ||
                type!=SOCK_SEQPACKET) code="CONFIG_WAVE";
            else if (local_motion!=(motion!=NULL) || !json_is_true(json_object_get(payload,"confirmed"))) code="CONFIG_CONFIRM";
            else {
                const char *error=config_error(json_object_get(payload,"args"),a,session_hold,json_object_get(payload,"hold_profile"),motion);
                if (error) code=error;
                else if (anchor) {
                    json_t *center=json_object_get(anchor,"center"),*serial=json_object_get(anchor,"serial");
                    if (!session_hold || extended || !json_is_integer(center) || !json_is_integer(serial) ||
                        json_integer_value(center)<INT_MIN || json_integer_value(center)>INT_MAX ||
                        json_integer_value(serial)<0 || json_integer_value(serial)>UINT32_MAX) code="CONFIG_HOLD";
                    else {
                        hold_anchor.center=(int32_t)json_integer_value(center);
                        hold_anchor.serial=(uint32_t)json_integer_value(serial);
                    }
                }
                else if (extended && !parse_signal(payload,&plan,a,motion,initial)) code="CONFIG_SIGNAL";
            }
            if (!strcmp(code,"OK")) {
                diagnostic("[%s] run=%s kind=%d %s",cmd,run,a[0],
                    a[0]==0?"PDO通信（励磁指令なし）":a[0]==1?"現在位置保持":"相対位置移動");
                if (extended) diagnostic("[SIGNAL] shape=%d count=%d pre=%d duration=%d post=%d",
                                         plan.shape,a[5],plan.pre,plan.duration,plan.post);
                char marker[80];
                snprintf(marker,sizeof marker,"run-%s",run);
                int guard=open(marker,O_WRONLY|O_CREAT|O_EXCL,0600);
                if (guard<0) code="DUPLICATE_OR_IO";
                else {
                    close(guard);
                    if (pipe2(pipes,O_NONBLOCK|O_CLOEXEC)) code="PIPE";
                    else {
                        pid=fork();
                        if (!pid) {
                            close(fd);close(listener);close(pipes[1]);
                            _exit(run_engine(a,pipes[0],wave,extended?&plan:NULL,anchor?&hold_anchor:NULL));
                        }
                        close(pipes[0]);
                        heartbeat=pipes[1];
                        if (pid<0) {pid=0;code="FORK";}
                    }
                }
            }
        } else if (pid>0 && (!strcmp(cmd,"HEARTBEAT") || !strcmp(cmd,"STOP_RUN") || !strcmp(cmd,"GET_STATE"))) {
            if (heartbeat>=0 && !strcmp(cmd,"STOP_RUN")) {
                diagnostic("[STOP_RUN] 停止要求を受信");
                close(heartbeat);heartbeat=-1;
            }
            int w=0;
            pid_t done=waitpid(pid,&w,WNOHANG);
            if (done==pid) {
                status=WIFEXITED(w)?WEXITSTATUS(w):71;
                result_log(status);
                pid=0;
            } else if (done<0) code="WAIT";
            else if (heartbeat>=0 && !strcmp(cmd,"HEARTBEAT") && write(heartbeat,".",1)<0 && errno!=EPIPE) code="PIPE";
        } else if (strcmp(cmd,"GET_STATE")) code="SEQUENCE";
        if (wave>=0) close(wave);
        if (strcmp(code,"OK")) diagnostic("[IPC] %s 拒否 code=%s%s",cmd,code,
            !strncmp(code,"CONFIG",6)?" / 開始前に拒否・試験ワーカー未起動":"");
        int failed=reply(fd,id,code,status);
        json_decref(req);
        if (failed || strcmp(code,"OK") || status>=0) break;
        deadline=millis()+(pid?500:2000);
    }
    if (heartbeat>=0) close(heartbeat);
    if (pid>0) {
        diagnostic("[STOP] 切断・監視期限切れ・終了要求による停止確認中 run=%s",run);
        int w=0;
        long long end=millis()+3500;
        pid_t done;
        while ((done=waitpid(pid,&w,WNOHANG))==0) {
            if (millis()>end) {diagnostic("[ERROR] 停止確認期限超過");kill(pid,SIGKILL);done=waitpid(pid,&w,0);break;}
            usleep(10000);
        }
        result_log(done==pid && WIFEXITED(w)?WEXITSTATUS(w):71);
    }
}

int main(void) {
    signal(SIGPIPE,SIG_IGN);
    signal(SIGTERM,quit); signal(SIGINT,quit);
    umask(0077);
    const char *path=getenv("MOTORLAB_DEVICE_PROFILE");
    int configured=path && *path;
    if (path && *path && path[0]!='/') {
        char *absolute=realpath(path,NULL);
        if (!absolute || setenv("MOTORLAB_DEVICE_PROFILE",absolute,1)) return 1;
        free(absolute);
    }
    const char *dir=getenv("MOTORLAB_RUNTIME_DIR");
    char fallback[64];
    snprintf(fallback,sizeof fallback,"/tmp/motorlab-%u",(unsigned)getuid());
    if (!dir || !*dir) dir=fallback;
    struct stat st;
    if (dir[0]!='/' || strlen(dir)+sizeof("/control.sock")>sizeof(((struct sockaddr_un*)0)->sun_path) ||
        (mkdir(dir,0700) && errno!=EEXIST) || chdir(dir) || stat(".",&st) ||
        st.st_uid!=getuid() || (st.st_mode&0777)!=0700) {
        fprintf(stderr,"Invalid private runtime directory: %s\n",dir);return 1;
    }
    stop_trace=mmap(NULL,sizeof *stop_trace,PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    if (stop_trace==MAP_FAILED) {perror("stop trace");return 1;}
    first_issue=mmap(NULL,sizeof *first_issue,PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    if (first_issue==MAP_FAILED) {perror("diagnostic snapshot");return 1;}
    if (start_logger()) {perror("logger");return 1;}
    int lock=open("lock",O_CREAT|O_RDWR|O_CLOEXEC,0600);
    if (lock<0 || flock(lock,LOCK_EX|LOCK_NB)) {perror("engine lock");return 1;}
    struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path="control.sock"};
    int listener=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
    unlink(addr.sun_path);
#ifndef MOCK_ENGINE
    if (startup(&quitting) || quitting) {
        fprintf(stderr,"[BOOT] 初期化未完了。試験を受け付けません。機器・IgHログを確認してください。\n");
        return 1;
    }
    fprintf(stderr,"[BOOT] 確認完了。工程00で機器を再確認してください。\n");
#endif
    if (listener<0 || bind(listener,(struct sockaddr*)&addr,sizeof addr) || listen(listener,2)) {
        perror("control.sock");return 1;
    }
    fprintf(stderr,"MotorLab IPC v1 %s %s/control.sock\n",BACKEND,dir);
    diagnostic("[IDLE] 接続待ち / 工程00とOKはPython側。試験開始時に接続 / profile=%s",
               configured?"指定あり":"未指定（工程02は画面で設定）");
    while (!quitting) {
        struct pollfd p={.fd=listener,.events=POLLIN};
        if (poll(&p,1,200)<=0) continue;
        int fd=accept4(listener,NULL,NULL,SOCK_CLOEXEC|SOCK_NONBLOCK);
        if (fd>=0) {serve(fd,listener);close(fd);if (!quitting) diagnostic("[IDLE] 接続待ち");}
    }
    close(listener);unlink(addr.sun_path);
    return 0;
}
