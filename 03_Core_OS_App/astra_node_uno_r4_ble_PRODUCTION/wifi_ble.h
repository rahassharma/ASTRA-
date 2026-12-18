#ifndef ASTRA_WIFI_BLE_H
#define ASTRA_WIFI_BLE_H
// Experimental until independently verified on physical UNO R4 hardware,
// including OTA preservation, power loss and BLE interoperability.
#include <EEPROM.h>
#include <AES.h>
#include <GCM.h>
#include <SHA256.h>
#include "wifi_store.h"
extern "C" {
#include "common_data.h"
fsp_err_t HW_SCE_McuSpecificInit(void);
fsp_err_t HW_SCE_RNG_Read(uint32_t *out);
}
namespace astra_wifi_ble {
using namespace astra_wifi;
BLECharacteristic statusCharacteristic("12345678-1234-5678-1234-567812345681",BLERead,18);
BLECharacteristic dataCharacteristic("12345678-1234-5678-1234-567812345682",BLEWrite,20);
struct EEPROMStorage {
  size_t size()const{return EEPROM.length();}
  bool read(size_t at,uint8_t *out,size_t n){
    if((at!=SLOT_A && at!=SLOT_B)||n!=RECORD||at+n>size())return false;
    Record r;EEPROM.get((int)at,r);memcpy(out,r.bytes,n);return true;
  }
  bool write(size_t at,const uint8_t *in,size_t n){
    if((at!=SLOT_A && at!=SLOT_B)||n!=RECORD||at+n>size())return false;
    Record r;memcpy(r.bytes,in,n);EEPROM.put((int)at,r);return true;
  }
};
// A compatibility format hint, not proof of behavior or flash survival.
__attribute__((used)) static const volatile char wifiCompatibilityTag[] = "ASTRA-WIFI-STORE-V1";
static Record current;
static uint8_t challenge[12], packet[130], nextChunk=0;
static size_t used=0;
static bool ready=false, connected=false, challengeValid=false;
static const char* network(){return reinterpret_cast<const char*>(current.bytes+SSID);}
static const char* password(){return reinterpret_cast<const char*>(current.bytes+PASSWORD);}
static uint32_t revision(){return get32(current.bytes+REV);}
static void publish(uint8_t state){
  uint8_t out[18]={};out[0]=state;put32(out+1,ready?revision():0);memcpy(out+5,challenge,12);out[17]=nextChunk;
  statusCharacteristic.writeValue(out,sizeof out);
}
static bool begin(const char *ssid,const char *pass){
  if(wifiCompatibilityTag[0]!='A')return false;
  static_assert(FLASH_BLOCK_SIZE==BLOCK,"Unexpected UNO data flash block size");
  EEPROMStorage store;int slot=-1;Result state=load(store,current,slot);
  if(state==Result::EMPTY){
    Record seed;if(make(seed,1,ssid,pass)!=Result::OK || save(store,seed)!=Result::OK)return false;
    current=seed;state=Result::OK;
  }
  ready=state==Result::OK;return ready;
}
static void setupService(BLEService &service){
  service.addCharacteristic(statusCharacteristic);service.addCharacteristic(dataCharacteristic);publish(0);
}
static void session(bool active){
  if(active==connected)return;
  connected=active;used=0;nextChunk=0;memset(packet,0,sizeof packet);challengeValid=false;
  if(active && ready){
    uint32_t words[4]={};
    static bool rngReady=false;
    if(!rngReady)rngReady=HW_SCE_McuSpecificInit()==FSP_SUCCESS;
    if(rngReady && HW_SCE_RNG_Read(words)==FSP_SUCCESS){
      memcpy(challenge,words,12);challengeValid=true;
    }
    memset(words,0,sizeof words);
  }
  if(!challengeValid)memset(challenge,0,sizeof challenge);
  publish(challengeValid?0:4);
}
static bool decryptAndSave(){
  if(!challengeValid || !ready || revision()==0xffffffffu || get32(packet)!=revision()+1)return false;
  // Derive an independent key from the 256-bit device token. AAD binds the
  // request to this ID, active hardware challenge and exact next revision.
  const char keyLabel[]="ASTRA-BLE-WIFI-KEY/1\0", aadLabel[]="ASTRA-WIFI/1\0";
  uint8_t keyInput[sizeof(keyLabel)-1+43],key[32],aad[sizeof(aadLabel)-1+64+1+12+4];
  memcpy(keyInput,keyLabel,sizeof(keyLabel)-1);memcpy(keyInput+sizeof(keyLabel)-1,ASTRA_DEVICE_TOKEN,43);
  SHA256 hash;hash.update(keyInput,sizeof keyInput);hash.finalize(key,sizeof key);hash.clear();
  memset(keyInput,0,sizeof keyInput);
  size_t n=0;memcpy(aad+n,aadLabel,sizeof(aadLabel)-1);n+=sizeof(aadLabel)-1;
  const size_t idLen=strlen(ASTRA_DEVICE_ID);
  if(!idLen || idLen>64){memset(key,0,sizeof key);return false;}
  memcpy(aad+n,ASTRA_DEVICE_ID,idLen);n+=idLen;aad[n++]=0;memcpy(aad+n,challenge,12);n+=12;
  memcpy(aad+n,packet,4);n+=4;
  uint8_t plain[98]={};GCM<AES256> cipher;
  bool ok=cipher.setKey(key,sizeof key) && cipher.setIV(packet+4,12);
  if(ok){cipher.addAuthData(aad,n);cipher.decrypt(plain,packet+16,sizeof plain);ok=cipher.checkTag(packet+114,16);}
  cipher.clear();memset(key,0,sizeof key);memset(aad,0,sizeof aad);
  if(!ok){memset(plain,0,sizeof plain);return false;}
  const size_t sl=plain[0],pl=plain[33];
  if(!sl||sl>32||pl>64||memchr(plain+1,0,sl)||memchr(plain+34,0,pl)){
    memset(plain,0,sizeof plain);return false;
  }
  char ssid[33]={},pass[65]={};memcpy(ssid,plain+1,sl);memcpy(pass,plain+34,pl);
  Record next;Result made=make(next,get32(packet),ssid,pass);
  memset(plain,0,sizeof plain);memset(ssid,0,sizeof ssid);memset(pass,0,sizeof pass);
  if(made!=Result::OK)return false;
  EEPROMStorage store;Result saved=save(store,next);
  if(saved!=Result::OK){memset(&next,0,sizeof next);return false;}
  current=next;memset(&next,0,sizeof next);return true;
}
// Called after BLE.poll(); return true only after an authenticated verified save.
static bool poll(){
  if(!dataCharacteristic.written())return false;
  int len=dataCharacteristic.valueLength();const uint8_t *value=dataCharacteristic.value();
  if(!connected || !challengeValid || len<2 || len>20){used=0;nextChunk=0;publish(3);return false;}
  if(value[0]==0){used=0;nextChunk=0;memset(packet,0,sizeof packet);}
  size_t count=(size_t)len-1;
  if(value[0]!=nextChunk || count>sizeof(packet)-used ||
     (used+count<sizeof(packet) && count!=19)){
    used=0;nextChunk=0;memset(packet,0,sizeof packet);publish(3);return false;
  }
  memcpy(packet+used,value+1,count);used+=count;nextChunk++;
  if(used<sizeof packet){publish(1);return false;}
  bool ok=decryptAndSave();used=0;nextChunk=0;memset(packet,0,sizeof packet);publish(ok?2:3);return ok;
}
}
#endif
