#include "identity_store.h"
#include <cassert>
#include <vector>
using namespace astra_identity;
struct Fake {
  std::vector<uint8_t> data=std::vector<uint8_t>(8192,0xff);
  int remaining=-1; int writes=0;
  size_t size() const {return data.size();}
  bool read(size_t at,uint8_t *out,size_t n) {
    if(at+n>data.size())return false;
    memcpy(out,data.data()+at,n);return true;
  }
  bool write(size_t at,const uint8_t *in,size_t n) {
    ++writes; assert(at==SLOT_A || at==SLOT_B);
    if (at+n>data.size()) return false;
    // A flash page update may be interrupted after erase and any byte.
    size_t base=at/BLOCK*BLOCK; memset(data.data()+base,0xff,BLOCK);
    for(size_t i=0;i<n;i++) {
      if (remaining==0) return false;
      if (remaining>0) --remaining;
      data[at+i]=in[i];
    }
    return true;
  }
};
int main() {
  Record one,two,out;
  const char *token="0123456789012345678901234567890123456789012";
  assert(make(one,"node-one",token,"ssid","secret","")==Result::OK);
  assert(make(two,"node-two",token,"ssid","secret","")==Result::OK);
  Fake baseline;
  for(size_t i=0;i<BLOCK;i++) baseline.data[i]=uint8_t(i);
  auto profile=baseline.data;
  assert(load(baseline,out)==Result::EMPTY);
  assert(provision(baseline,one)==Result::OK && valid(out=one));
  assert(!memcmp(baseline.data.data(),profile.data(),BLOCK));
  assert(load(baseline,out)==Result::OK && !memcmp(out.bytes,one.bytes,RECORD_SIZE));
  int n=baseline.writes; assert(provision(baseline,one)==Result::OK && baseline.writes==n);
  assert(provision(baseline,two)==Result::CONFLICT && baseline.writes==n);
  baseline.data[SLOT_A+20] ^= 1;
  assert(load(baseline,out)==Result::OK && !memcmp(out.bytes,one.bytes,RECORD_SIZE));
  assert(provision(baseline,one)==Result::OK);
  memcpy(baseline.data.data()+SLOT_A,two.bytes,RECORD_SIZE);
  assert(load(baseline,out)==Result::CONFLICT);
  assert(provision(baseline,one)==Result::CONFLICT);
  // Simulate loss at every byte across two writes. Retrying never replaces a valid identity.
  for(int cut=0;cut<=2*int(RECORD_SIZE);++cut) {
    Fake f; f.remaining=cut;
    Result first=provision(f,one);
    assert(first==Result::OK || first==Result::STORAGE_ERROR);
    auto state=load(f,out); assert(state==Result::EMPTY || state==Result::CORRUPT || state==Result::OK);
    if(state==Result::OK) assert(!memcmp(out.bytes,one.bytes,RECORD_SIZE));
    f.remaining=-1;
    if(state==Result::CORRUPT) assert(provision(f,one)==Result::CORRUPT);
    assert(provision(f,one,true)==Result::OK);
    assert(load(f,out)==Result::OK && !memcmp(out.bytes,one.bytes,RECORD_SIZE));
    assert(provision(f,two)==Result::CONFLICT);
  }
  // A torn repair must leave the other valid block usable throughout.
  for(int cut=0;cut<int(RECORD_SIZE);++cut) {
    Fake f; assert(provision(f,one)==Result::OK);
    f.data[SLOT_A+10] ^= 1; f.remaining=cut;
    assert(provision(f,one)==Result::STORAGE_ERROR);
    assert(load(f,out)==Result::OK && !memcmp(out.bytes,one.bytes,RECORD_SIZE));
    f.remaining=-1; assert(provision(f,one)==Result::OK);
  }
  // Recovery must not adopt an unrelated corrupt record, even if authorized.
  Fake unrelated;
  unrelated.data[SLOT_A] = 0;
  assert(provision(unrelated,one,true)==Result::CORRUPT);
  assert(unrelated.writes==0);
  // A partially programmed byte with desired zero bits still at one is recoverable.
  Fake partial;
  partial.data[SLOT_A] = uint8_t(one.bytes[0] | 0x80);
  assert(provision(partial,one,true)==Result::OK);
  Fake small; small.data.resize(2100);
  assert(load(small,out)==Result::STORAGE_ERROR);
  assert(make(out,"bad id",token,"ssid","secret","")==Result::INVALID);
  assert(make(out,"ok","short","ssid","secret","")==Result::INVALID);
}
