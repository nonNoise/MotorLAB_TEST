/* Stopped-machine inventory only. No domains, downloads or state changes. */
#include <ecrt.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <jansson.h>
#define MODEL_SCAN_TABLE
#include "model_config.h"

static int inspect(ec_master_t *master,ec_slave_info_t *s) {
    ec_master_info_t info;
    return !ecrt_master(master,&info) && info.link_up && !info.scan_busy &&
        info.slave_count==1 && !ecrt_master_get_slave(master,0,s) &&
        s->vendor_id==VENDOR && s->product_code==PRODUCT &&
        s->revision_number==MODEL_REVISION && !s->error_flag &&
        s->al_state==EC_AL_STATE_PREOP;
}

static int read_pdos(ec_master_t *master,const ec_slave_info_t *slave,json_t *list) {
    for (unsigned i=0;i<slave->sync_count;i++) {
        ec_sync_info_t sm;
        if (ecrt_master_get_sync_manager(master,0,i,&sm)) return -1;
        for (unsigned j=0;j<sm.n_pdos;j++) {
            ec_pdo_info_t p;
            if (ecrt_master_get_pdo(master,0,i,j,&p)) return -1;
            if (sm.dir!=EC_DIR_OUTPUT && sm.dir!=EC_DIR_INPUT) return -1;
            json_t *entries=json_array();
            json_array_append_new(list,json_pack("{s:i,s:i,s:s,s:o}","sm",(int)i,"index",(int)p.index,
                "direction",sm.dir==EC_DIR_OUTPUT?"RxPdo":"TxPdo","entries",entries));
            for (unsigned k=0;k<p.n_entries;k++) {
                ec_pdo_entry_info_t e;
                if (ecrt_master_get_pdo_entry(master,0,i,j,k,&e)) return -1;
                json_array_append_new(entries,json_pack("[i,i,i]",(int)e.index,(int)e.subindex,(int)e.bit_length));
            }
        }
    }
    return json_array_size(list)?0:-1;
}

static int scan(ec_master_t *m,json_t *result) {
    ec_slave_info_t s,end;
    if (!inspect(m,&s)) return 2;
    json_t *pdos=json_array(),*objects=json_object();
    json_object_set_new(result,"pdo_mapping",pdos);
    json_object_set_new(result,"objects",objects);
    json_object_set_new(result,"serial",json_integer(s.serial_number));
    json_object_set_new(result,"model_hash",json_string(MODEL_HASH));
    if (read_pdos(m,&s,pdos)) return 3;
    for (size_t i=0;i<sizeof(scan_table)/sizeof(scan_table[0]);i++) {
        uint8_t bytes[256];
        char hex[sizeof(bytes)*2+1]={0},key[12];
        size_t n=0;
        uint32_t abort_code=0;
        unsigned idx=scan_table[i][0],sub=scan_table[i][1];
        snprintf(key,sizeof key,"%04X:%02X",idx,sub);
        if (ecrt_master_sdo_upload(m,0,idx,sub,bytes,sizeof bytes,&n,&abort_code) || n>sizeof bytes) {
            json_object_set_new(objects,key,json_pack("{s:I}","abort",(json_int_t)abort_code));
            continue;
        }
        for (size_t k=0;k<n;k++) snprintf(hex+2*k,3,"%02x",bytes[k]);
        json_object_set_new(objects,key,json_pack("{s:s}","hex",hex));
    }
    return inspect(m,&end) && end.serial_number==s.serial_number?0:4;
}

int main(void) {
    ec_master_t *m=ecrt_open_master(0);
    if (!m) return 1;
    json_t *data=json_object();
    int status=scan(m,data);
    ecrt_release_master(m);
    if (!status && json_dumpf(data,stdout,JSON_COMPACT)) status=5;
    json_decref(data);
    return status;
}
