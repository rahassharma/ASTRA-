#include <assert.h>
#include <string.h>
#include <stdio.h>
#include "../../03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/wifi_store.h"
using namespace astra_wifi;
struct Flash {
  uint8_t mem[8192];int fail=-1;
  Flash(){memset(mem,0xff,sizeof mem);}
  size_t size()const{return sizeof mem;}
  bool read(size_t at,uint8_t *p,size_t n){if(at+n>sizeof mem)return false;memcpy(p,mem+at,n);return true;}
  bool write(size_t at,const uint8_t *p,size_t n){
    if((at!=SLOT_A&&at!=SLOT_B)||n!=RECORD)return false;
    memset(mem+at,0xff,BLOCK);
    for(size_t i=0;i<n;i++){if(fail>=0&&int(i)==fail)return false;mem[at+i]=p[i];}
    return true;
  }
};
int main(){
  Flash original;Record first,second,loaded;int slot;
  assert(load(original,loaded,slot)==Result::EMPTY);
  assert(make(first,1,"old-ssid","old-password")==Result::OK);
  assert(save(original,first)==Result::OK);
  assert(make(second,2,"new-ssid","new-password")==Result::OK);
  for(int n=0;n<int(RECORD);n++){
    Flash crashed=original;crashed.fail=n;
    assert(save(crashed,second)==Result::STORAGE_ERROR);
    assert(load(crashed,loaded,slot)==Result::OK);
    assert(!memcmp(&loaded,&first,sizeof first));
  }
  assert(save(original,second)==Result::OK);
  assert(load(original,loaded,slot)==Result::OK&&get32(loaded.bytes+REV)==2);
  assert(save(original,first)==Result::STALE);
  assert(save(original,second)==Result::OK);
  Record conflict;assert(make(conflict,2,"other","pw")==Result::OK);
  assert(save(original,conflict)==Result::CONFLICT);
  assert(original.mem[0]==0xff&&original.mem[1024]==0xff&&original.mem[2048]==0xff);
  Flash corrupt;corrupt.mem[SLOT_A]=0;assert(load(corrupt,loaded,slot)==Result::CORRUPT);
  assert(save(corrupt,first)==Result::CORRUPT);
  puts("Wi-Fi records: revision checks, block isolation and all simulated torn writes passed.");
}
