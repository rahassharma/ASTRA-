package com.astra.soilsense.ble

/**
 * A minimal `navigator.bluetooth` polyfill, injected into Core_UI.html before any of its own
 * scripts run (see MainActivity.installBlePolyfill()). Every method here just forwards to the
 * `AstraBleBridge` Java object MainActivity registers via addJavascriptInterface(), and resolves
 * the Promise once [AstraWebBleBridge] calls back into `window.__astraBleResolve`.
 *
 * Only the exact Web Bluetooth surface Core_UI.html actually uses is implemented (confirmed by
 * grepping that file for navigator.bluetooth/getPrimaryService/getCharacteristic/readValue/
 * writeValue/gattserverdisconnected): requestDevice(), device.gatt.connect(),
 * server.getPrimaryService(), service.getCharacteristic(), characteristic.readValue()/
 * .writeValue(), and the 'gattserverdisconnected' event. Notifications
 * (startNotifications/'characteristicvaluechanged') are NOT used by Core_UI.html -- it polls
 * readValue() on a timer instead -- so this polyfill doesn't need to implement them either.
 */
const val BLE_POLYFILL_JS = """
(function () {
  if (window.__astraBlePolyfillInstalled) return;
  window.__astraBlePolyfillInstalled = true;

  var pending = {};
  var nextId = 1;
  var disconnectListeners = [];

  window.__astraBleResolve = function (id, ok, value) {
    var p = pending[id];
    delete pending[id];
    if (!p) return;
    if (ok) { p.resolve(value); } else { p.reject(new Error(String(value))); }
  };

  window.__astraBleFireDisconnect = function () {
    disconnectListeners.forEach(function (fn) {
      try { fn({}); } catch (e) { /* listener threw, ignore */ }
    });
  };

  function callNative(fnName, args) {
    return new Promise(function (resolve, reject) {
      if (typeof AstraBleBridge === 'undefined' || !AstraBleBridge[fnName]) {
        reject(new Error('Native BLE bridge unavailable: ' + fnName));
        return;
      }
      var id = nextId++;
      pending[id] = { resolve: resolve, reject: reject };
      var callArgs = [id].concat(args || []);
      AstraBleBridge[fnName].apply(AstraBleBridge, callArgs);
    });
  }

  function makeCharacteristic(uuid) {
    return {
      uuid: uuid,
      readValue: function () {
        return callNative('readCharacteristic', [uuid]).then(function (num) {
          return {
            getFloat32: function () { return num; },
            getUint8: function () { return num; },
            getInt8: function () { return num; }
          };
        });
      },
      writeValue: function (arr) {
        var bytes = (arr instanceof Uint8Array) ? arr : new Uint8Array(arr);
        return callNative('writeCharacteristic', [uuid + ':' + bytes[0]]).then(function () {});
      }
    };
  }

  var service = {
    getCharacteristic: function (uuid) {
      return Promise.resolve(makeCharacteristic(String(uuid).toLowerCase()));
    }
  };

  var server = {
    getPrimaryService: function () { return Promise.resolve(service); }
  };

  var device = {
    gatt: {
      connect: function () {
        return callNative('gattConnect', []).then(function () { return server; });
      }
    },
    addEventListener: function (evt, fn) {
      if (evt === 'gattserverdisconnected') disconnectListeners.push(fn);
    },
    removeEventListener: function (evt, fn) {
      var idx = disconnectListeners.indexOf(fn);
      if (idx >= 0) disconnectListeners.splice(idx, 1);
    }
  };

  navigator.bluetooth = {
    requestDevice: function () {
      return callNative('requestDevice', []).then(function () { return device; });
    }
  };
})();
"""
