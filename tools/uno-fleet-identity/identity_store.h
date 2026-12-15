// Experimental, host-testable design. Not wired into production firmware.
// Two independent data-flash blocks; never write the crop-profile block at 0.
#ifndef ASTRA_EXPERIMENTAL_IDENTITY_STORE_H
#define ASTRA_EXPERIMENTAL_IDENTITY_STORE_H
#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace astra_identity {
constexpr size_t SLOT_A = 1024, SLOT_B = 2048, BLOCK = 1024;
constexpr size_t ID = 4, TOKEN = 69, SSID = 113, PASSWORD = 146,
                 PING = 211, CRC = 340, RECORD_SIZE = 344;
static_assert(RECORD_SIZE <= BLOCK, "Identity record must fit in one block");
struct Record { uint8_t bytes[RECORD_SIZE]; };
enum class Result { OK, EMPTY, CORRUPT, CONFLICT, INVALID, STORAGE_ERROR };

inline uint32_t checksum(const uint8_t *data, size_t size) {
  uint32_t crc = 0xffffffffu;
  for (size_t i = 0; i < size; ++i) {
    crc ^= data[i];
    for (int j = 0; j < 8; ++j) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
  }
  return ~crc;
}
inline bool bounded(const char *s, size_t cap, bool required) {
  if (!s) return false;
  size_t n = 0; while (n < cap && s[n]) ++n;
  return n < cap && (!required || n != 0);
}
inline bool valid_id(const char *s) {
  if (!bounded(s, 65, true)) return false;
  for (size_t i=0; s[i]; ++i) {
    const char c=s[i];
    if (!((c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9') || c=='_' || c=='-')) return false;
  }
  return true;
}
inline bool valid_token(const char *s) {
  if (!bounded(s, 44, true) || strlen(s) != 43) return false;
  for (size_t i=0; i<43; ++i) {
    const char c=s[i];
    if (!((c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9') || c=='_' || c=='-')) return false;
  }
  return true;
}
inline Result make(Record &r, const char *id, const char *token, const char *ssid,
                   const char *password, const char *ping) {
  if (!valid_id(id) || !valid_token(token) || !bounded(ssid,33,true) ||
      !bounded(password,65,false) || !bounded(ping,129,false)) return Result::INVALID;
  memset(r.bytes,0,sizeof r.bytes);
  r.bytes[0]='A'; r.bytes[1]='S'; r.bytes[2]='I'; r.bytes[3]=1;
  memcpy(r.bytes+ID,id,strlen(id)); memcpy(r.bytes+TOKEN,token,strlen(token));
  memcpy(r.bytes+SSID,ssid,strlen(ssid)); memcpy(r.bytes+PASSWORD,password,strlen(password));
  memcpy(r.bytes+PING,ping,strlen(ping));
  const uint32_t c=checksum(r.bytes, CRC);
  for (int i=0;i<4;i++) r.bytes[CRC+i]=(uint8_t)(c>>(8*i));
  return Result::OK;
}
inline bool valid(const Record &r) {
  if (r.bytes[0]!='A' || r.bytes[1]!='S' || r.bytes[2]!='I' || r.bytes[3]!=1) return false;
  uint32_t c=0; for (int i=0;i<4;i++) c |= uint32_t(r.bytes[CRC+i])<<(8*i);
  if (c != checksum(r.bytes,CRC)) return false;
  return valid_id(reinterpret_cast<const char*>(r.bytes+ID)) &&
         valid_token(reinterpret_cast<const char*>(r.bytes+TOKEN)) &&
         bounded(reinterpret_cast<const char*>(r.bytes+SSID),33,true) &&
         bounded(reinterpret_cast<const char*>(r.bytes+PASSWORD),65,false) &&
         bounded(reinterpret_cast<const char*>(r.bytes+PING),129,false);
}
// Storage.read / write return false on error. Bounds are checked before access.
template<class Storage> Result load(Storage &s, Record &out) {
  if (s.size() < SLOT_B+BLOCK) return Result::STORAGE_ERROR;
  Record a,b; if (!s.read(SLOT_A,a.bytes,RECORD_SIZE) || !s.read(SLOT_B,b.bytes,RECORD_SIZE)) return Result::STORAGE_ERROR;
  const bool av=valid(a), bv=valid(b);
  if (av && bv && memcmp(a.bytes,b.bytes,RECORD_SIZE)) return Result::CONFLICT;
  if (!av && !bv) {
    bool blank=true;
    for (size_t i=0;i<RECORD_SIZE;++i) if (a.bytes[i]!=0xff || b.bytes[i]!=0xff) { blank=false; break; }
    return blank ? Result::EMPTY : Result::CORRUPT;
  }
  out=av ? a : b; return Result::OK;
}
// Recovery after a torn initial write must be explicitly authorized by a trusted
// device-specific bootstrap. Shared firmware must never guess missing credentials.
// While writing an erased flash block, interrupted bits may remain 1 but cannot
// become 0 where the desired bit is 1. Reject unrelated nonblank data.
template<class Storage> Result provision(Storage &s, const Record &wanted, bool recover_initial = false) {
  if (!valid(wanted)) return Result::INVALID;
  if (s.size() < SLOT_B+BLOCK) return Result::STORAGE_ERROR;
  Record a,b;
  if (!s.read(SLOT_A,a.bytes,RECORD_SIZE) || !s.read(SLOT_B,b.bytes,RECORD_SIZE)) return Result::STORAGE_ERROR;
  const bool av=valid(a), bv=valid(b);
  if (!av && !bv) {
    for (size_t i=0;i<RECORD_SIZE;++i) {
      if (a.bytes[i]==0xff && b.bytes[i]==0xff) continue;
      if (!recover_initial || (a.bytes[i] & wanted.bytes[i]) != wanted.bytes[i] ||
          (b.bytes[i] & wanted.bytes[i]) != wanted.bytes[i]) return Result::CORRUPT;
    }
  }
  if ((av && memcmp(a.bytes,wanted.bytes,RECORD_SIZE)) || (bv && memcmp(b.bytes,wanted.bytes,RECORD_SIZE))) return Result::CONFLICT;
  for (int slot=0;slot<2;slot++) {
    if ((slot==0 && av) || (slot==1 && bv)) continue;
    const size_t address=slot==0 ? SLOT_A : SLOT_B;
    if (!s.write(address,wanted.bytes,RECORD_SIZE)) return Result::STORAGE_ERROR;
    Record verify;
    if (!s.read(address,verify.bytes,RECORD_SIZE) || memcmp(verify.bytes,wanted.bytes,RECORD_SIZE) || !valid(verify)) return Result::STORAGE_ERROR;
  }
  return Result::OK;
}
}
#endif
