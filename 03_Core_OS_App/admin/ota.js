"use strict";
// Local packaging and signing. The private key is non-extractable once stored.
const AstraOta = (() => {
  const MAX_UNO = 0x40000 - 0x4000;
  const fail = (message) => { throw Error(message); };
  const hex = (data) => Array.from(data, b => b.toString(16).padStart(2, "0")).join("");
      // Arduino UNOR4WIFI: 11-bit ring position, four-bit length minus two, MSB first.
      function compress(src) {
        const data = [],
          head = new Int32Array(65536).fill(-1),
          prev = new Int32Array(src.length);
        let bits = 0,
          n = 0;
        function write(v, width) {
          bits = (bits << width) | v;
          n += width;
          while (n >= 8) {
            n -= 8;
            data.push((bits >>> n) & 255);
          }
          bits &= (1 << n) - 1;
        }
        const pair = (i) => src[i] * 256 + src[i + 1];
        for (let i = 0; i < src.length;) {
          let best = 1,
            pos = 0,
            limit = Math.min(17, src.length - i);
          if (limit >= 2)
            for (let j = head[pair(i)]; j >= 0 && i - j <= 2031; j = prev[j]) {
              let k = 2;
              while (k < limit && src[j + k] === src[i + k]) k++;
              if (k > best) {
                best = k;
                pos = j;
                if (k === limit) break;
              }
            }
          if (best === 1) write(256 + src[i], 9);
          else write((((2031 + pos) & 2047) << 4) | (best - 2), 16);
          for (let k = 0; k < best; k++, i++)
            if (i + 1 < src.length) {
              const h = pair(i);
              prev[i] = head[h];
              head[h] = i;
            }
        }
        if (n) data.push((bits << (8 - n)) & 255);
        return new Uint8Array(data);
      }
      function expand(src) {
        const ring = new Uint8Array(2048),
          out = new Uint8Array(MAX_UNO);
        ring.fill(32, 0, 2031);
        let bit = 0,
          used = 0;
        function read(n) {
          let v = 0;
          while (n--) {
            v = v * 2 + ((src[bit >> 3] >> (7 - (bit % 8))) & 1);
            bit++;
          }
          return v;
        }
        function append(b) {
          if (used >= MAX_UNO)
            fail("Expanded image exceeds UNO application flash.");
          ring[(2031 + used) & 2047] = b;
          out[used++] = b;
        }
        while (src.length * 8 - bit >= 9) {
          if (read(1)) append(read(8));
          else {
            if (src.length * 8 - bit < 15) fail("Incomplete LZSS stream.");
            const start = read(11),
              len = read(4) + 2;
            for (let j = 0; j < len; j++) append(ring[(start + j) & 2047]);
          }
        }
        if (read(src.length * 8 - bit) !== 0) fail("Invalid LZSS padding.");
        return out.slice(0, used);
      }
      function crc32(data) {
        let c = -1;
        for (const b of data) {
          c ^= b;
          for (let i = 0; i < 8; i++) c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
        }
        return ~c >>> 0;
      }
      function checkUno(raw) {
        if (raw.length < 64 || raw.length > MAX_UNO)
          fail("Expected a UNO R4 WiFi application of at most 240 KiB.");
        const v = new DataView(raw.buffer, raw.byteOffset, raw.length),
          sp = v.getUint32(0, true),
          entry = v.getUint32(4, true);
        if (
          sp <= 0x20000000 ||
          sp > 0x20008000 ||
          sp % 4 ||
          !(entry & 1) ||
          entry < 0x4001 ||
          entry >= 0x4000 + raw.length
        )
          fail(
            "Not a standard UNO R4 WiFi application vector table. Export the sketch without bootloader.",
          );
      }
      function checkOta(data) {
        const v = new DataView(data.buffer, data.byteOffset, data.length);
        if (
          data.length <= 20 ||
          v.getUint32(0, true) !== data.length - 8 ||
          v.getUint32(8, true) !== 0x23411002 ||
          data[19] !== 64 ||
          data.slice(12, 19).some(Boolean)
        )
          fail("Invalid UNO R4 WiFi compressed OTA header.");
        if (v.getUint32(4, true) !== crc32(data.subarray(8)))
          fail("Firmware CRC mismatch.");
        const raw = expand(data.subarray(20));
        checkUno(raw);
        return raw;
      }
      function makeOta(raw) {
        checkUno(raw);
        const packed = compress(raw),
          data = new Uint8Array(20 + packed.length),
          v = new DataView(data.buffer);
        v.setUint32(0, data.length - 8, true);
        v.setUint32(8, 0x23411002, true);
        data[19] = 64;
        data.set(packed, 20);
        v.setUint32(4, crc32(data.subarray(8)), true);
        const decoded = checkOta(data);
        if (
          decoded.length !== raw.length ||
          decoded.some((b, i) => b !== raw[i])
        )
          fail("Compression round trip failed.");
        return data;
      }

  const digest = async (data) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", data)));
  function database() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open("astra-admin-signing", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("keys");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(Error("Cannot access browser key storage."));
      request.onblocked = () => reject(Error("Browser key storage is blocked."));
    });
  }
  async function storage(mode, value, remove = false) {
    const db = await database();
    try {
      return await new Promise((resolve, reject) => {
        const tx = db.transaction("keys", mode);
        const store = tx.objectStore("keys");
        const req = mode === "readonly" ? store.get("release") : remove ? store.delete("release") : store.put(value, "release");
        let result;
        req.onsuccess = () => { result = req.result; };
        tx.oncomplete = () => resolve(result);
        tx.onabort = tx.onerror = () => reject(Error("Browser key storage failed."));
      });
    } finally { db.close(); }
  }
  async function importPem(file, expectedId) {
    if (!file || file.size > 8192) fail("Select a valid Ed25519 private PEM.");
    const match = (await file.text()).trim().match(/^-----BEGIN PRIVATE KEY-----\s*([A-Za-z0-9+/=\s]+)-----END PRIVATE KEY-----$/);
    if (!match) fail("Use an unencrypted Ed25519 PKCS#8 private PEM.");
    const der = Uint8Array.from(atob(match[1].replace(/\s/g, "")), c => c.charCodeAt(0));
    try {
      const temporary = await crypto.subtle.importKey("pkcs8", der, "Ed25519", true, ["sign"]);
      const jwk = await crypto.subtle.exportKey("jwk", temporary);
      const publicKey = await crypto.subtle.importKey("jwk", {kty:"OKP", crv:"Ed25519", x:jwk.x}, "Ed25519", true, ["verify"]);
      const id = (await digest(new Uint8Array(await crypto.subtle.exportKey("raw", publicKey)))).slice(0,16);
      if (!expectedId || id !== expectedId.toLowerCase()) fail(`Signing key ${id} does not match server key ${expectedId || "(missing)"}.`);
      const privateKey = await crypto.subtle.importKey("pkcs8", der, "Ed25519", false, ["sign"]);
      const probe = new TextEncoder().encode("ASTRA signing key check");
      if (!await crypto.subtle.verify("Ed25519", publicKey, await crypto.subtle.sign("Ed25519", privateKey, probe), probe)) fail("Signing key check failed.");
      const pair = {privateKey, publicKey, id};
      await storage("readwrite", pair);
      return pair;
    } finally { der.fill(0); }
  }
  async function getKey(expectedId) {
    const key = await storage("readonly");
    if (!key || !expectedId || key.id !== expectedId.toLowerCase()) fail("Import the private PEM matching the server key on this browser.");
    return key;
  }
  async function sign(key, device, board, version, image) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(device) || !/^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}(?:-[A-Za-z0-9.-]+)?$/.test(version)) fail("Invalid device ID or compiled version.");
    const hash = await digest(image);
    return signDigest(key, device, board, version, hash);
  }
  async function signDigest(key, device, board, version, hash) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(device) || !/^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}(?:-[A-Za-z0-9.-]+)?$/.test(version) || !/^[0-9a-f]{64}$/.test(hash)) fail("Invalid release details.");
    const message = new TextEncoder().encode(`ASTRA/1\n${device}\n${board}\n${version}\n${hash}\n`);
    const signature = new Uint8Array(await crypto.subtle.sign("Ed25519", key.privateKey, message));
    if (!await crypto.subtle.verify("Ed25519", key.publicKey, signature, message)) fail("Signature verification failed.");
    return { signature, digest:hash };
  }
  async function bootstrapMarker() {
    const chunks=[];
    for(let i=0;i<11;++i) chunks.push(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(`ASTRA identity template ${i}`))));
    const marker=new Uint8Array(344);
    for(let i=0;i<marker.length;i++) marker[i]=chunks[Math.floor(i/32)][i%32];
    return marker;
  }
  function identityRecord(entry) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry) ||
      Object.keys(entry).sort().join(",") !== "device,password,ssid,token") fail("Each manifest entry must contain only device, token, ssid and password.");
    const {device,token,ssid,password}=entry;
    if (![device,token,ssid,password].every(x=>typeof x==="string" && !x.includes("\0")) ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(device) || !/^[A-Za-z0-9_-]{43}$/.test(token)) fail("Invalid identity manifest entry.");
    const enc=new TextEncoder(), ssidBytes=enc.encode(ssid), passBytes=enc.encode(password);
    if (!ssidBytes.length || ssidBytes.length>32 || passBytes.length>64) fail("Invalid Wi-Fi credential byte length.");
    const data=new Uint8Array(344);
    data.set([65,83,73,1]);data.set(enc.encode(device),4);data.set(enc.encode(token),69);
    data.set(ssidBytes,113);data.set(passBytes,146);
    new DataView(data.buffer).setUint32(340,crc32(data.subarray(0,340)),true);
    return data;
  }
  async function prepareBootstrap(template) {
    checkUno(template);
    const marker=await bootstrapMarker(); let found=-1;
    for (let i=0;i+marker.length<=template.length;++i) {
      if (template[i]===marker[0] && marker.every((x,j)=>template[i+j]===x)) {
        if(found!==-1) fail("Bootstrap marker is duplicated."); found=i;
      }
    }
    if(found<8) fail("Select a valid experimental bootstrap application template.");
    return (entry) => { const result=template.slice(); result.set(identityRecord(entry),found); return result; };
  }
  async function setupFingerprint(device, token) {
    const tokenHash=await digest(new TextEncoder().encode(token));
    return digest(new TextEncoder().encode(`astra-setup-v1:${device}:${tokenHash}`));
  }
  function checkSharedUno(fileName, image) {
    const raw = /\.ota$/i.test(fileName) ? checkOta(image) : image;
    const marker = new TextEncoder().encode("ASTRA-COMMON-IDENTITY-V1:CORE\0");
    let found = 0;
    for (let i=0; i+marker.length<=raw.length; ++i)
      if (marker.every((byte,j) => raw[i+j] === byte)) ++found;
    if (found !== 1) fail("Select a tagged common-identity UNO build, not a device-specific image.");
  }
  function checkEmbeddedUnoId(fileName, image, device) {
    // A consistency check, not authentication: strings can be copied or spoofed,
    // and this cannot verify the corresponding secret token.
    const raw = /\.ota$/i.test(fileName) ? checkOta(image) : image;
    const id = new TextEncoder().encode(device);
    let found = false;
    for (let i = 0; i + id.length < raw.length; i++) {
      if (raw[i + id.length] === 0 && id.every((byte, j) => raw[i + j] === byte)) { found = true; break; }
    }
    if (!found) fail("Selected device ID was not found in the UNO image. Use that board’s own build. This check cannot verify the token.");
  }
  function packageImage(board, fileName, image) {
    if (board === "UNO R4 WiFi" && /\.bin$/i.test(fileName)) return makeOta(image);
    if (board === "UNO R4 WiFi" && /\.ota$/i.test(fileName)) { checkOta(image); return image; }
    if (board === "ESP32" && /\.bin$/i.test(fileName) && image.length > 256 && image[0] === 0xe9 && new DataView(image.buffer, image.byteOffset, image.byteLength).getUint32(32, true) === 0xabcd5432) return image;
    fail("Select a valid application image for the chosen board.");
  }
  const forgetKey = () => storage("readwrite", null, true);
  return { importPem, getKey, forgetKey, sign, signDigest, packageImage, checkEmbeddedUnoId, checkSharedUno, identityRecord, prepareBootstrap, setupFingerprint, hex };
})();
