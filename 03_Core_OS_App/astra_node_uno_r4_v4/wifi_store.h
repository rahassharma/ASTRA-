#ifndef ASTRA_WIFI_STORE_H
#define ASTRA_WIFI_STORE_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>

// UNO R4 data-flash blocks 3 and 4. Block 0 is the crop profile; 1 and 2
// belong to the separate identity experiment. Physical OTA retention is not
// established by these software tests.
namespace astra_wifi {
constexpr size_t BLOCK=1024, SLOT_A=3072, SLOT_B=4096, RECORD=112;
constexpr size_t REV=4, SSID=8, PASSWORD=41, CRC=108;
enum class Result { OK, EMPTY, CORRUPT, CONFLICT, INVALID, STORAGE_ERROR, STALE };
struct Record { uint8_t bytes[RECORD]; };
inline uint32_t crc32(const uint8_t *p,size_t n) {
  uint32_t crc=0xffffffffu;
  while(n--) {crc^=*p++;for(int j=0;j<8;j++)crc=(crc>>1)^(0xedb88320u & (0u-(crc&1u)));}
  return ~crc;
}
inline uint32_t get32(const uint8_t *p) { return uint32_t(p[0]) | uint32_t(p[1])<<8 | uint32_t(p[2])<<16 | uint32_t(p[3])<<24; }
inline void put32(uint8_t *p,uint32_t n) { for(int i=0;i<4;i++) p[i]=uint8_t(n>>(8*i)); }
inline bool bounded(const char *p,size_t n,bool required) {
  size_t i=0;while(i<n && p[i])i++;return i<n && (!required || i>0);
}
inline bool valid(const Record &r) {
  return !memcmp(r.bytes,"AWF1",4) && get32(r.bytes+REV)>0 &&
    get32(r.bytes+CRC)==crc32(r.bytes,CRC) &&
    bounded(reinterpret_cast<const char*>(r.bytes+SSID),33,true) &&
    bounded(reinterpret_cast<const char*>(r.bytes+PASSWORD),65,false);
}
inline Result make(Record &r,uint32_t rev,const char *ssid,const char *password) {
  if(!rev || !ssid || !password || !bounded(ssid,33,true) || !bounded(password,65,false))return Result::INVALID;
  memset(&r,0,sizeof r);memcpy(r.bytes,"AWF1",4);put32(r.bytes+REV,rev);
  memcpy(r.bytes+SSID,ssid,strlen(ssid));memcpy(r.bytes+PASSWORD,password,strlen(password));
  put32(r.bytes+CRC,crc32(r.bytes,CRC));return Result::OK;
}
// Storage adapter must read/write complete records in separate erase blocks.
template<class Storage> Result load(Storage &s,Record &out,int &slot) {
  if(s.size()<SLOT_B+BLOCK)return Result::STORAGE_ERROR;
  Record a,b;if(!s.read(SLOT_A,a.bytes,RECORD)||!s.read(SLOT_B,b.bytes,RECORD))return Result::STORAGE_ERROR;
  bool av=valid(a),bv=valid(b);
  if(!av && !bv) {
    bool blank=true;for(size_t i=0;i<RECORD;i++)if(a.bytes[i]!=0xff || b.bytes[i]!=0xff){blank=false;break;}
    return blank?Result::EMPTY:Result::CORRUPT;
  }
  if(av&&bv&&get32(a.bytes+REV)==get32(b.bytes+REV)&&memcmp(a.bytes,b.bytes,RECORD))return Result::CONFLICT;
  slot=(!bv || (av && get32(a.bytes+REV)>=get32(b.bytes+REV)))?0:1;
  out=slot==0?a:b;return Result::OK;
}
template<class Storage> Result save(Storage &s,const Record &next) {
  if(!valid(next))return Result::INVALID;
  Record old;int slot=-1;Result state=load(s,old,slot);
  if(state!=Result::OK && state!=Result::EMPTY)return state;
  if(state==Result::OK) {
    uint32_t previous=get32(old.bytes+REV),incoming=get32(next.bytes+REV);
    if(incoming==previous)return !memcmp(old.bytes,next.bytes,RECORD)?Result::OK:Result::CONFLICT;
    if(incoming<previous)return Result::STALE;
  }
  const size_t target=slot==0?SLOT_B:SLOT_A;
  if(!s.write(target,next.bytes,RECORD))return Result::STORAGE_ERROR;
  Record verify;
  if(!s.read(target,verify.bytes,RECORD)||memcmp(verify.bytes,next.bytes,RECORD)||!valid(verify))return Result::STORAGE_ERROR;
  return Result::OK;
}
}
#endif
