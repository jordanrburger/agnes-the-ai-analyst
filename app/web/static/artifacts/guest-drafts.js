(function () {
  "use strict";
  var PREFIX = "agnes.draft.v1:";
  var SIGNOUT = "agnes.draft.signout.v1:";
  var FIELDS = 200;
  var KEY_CHARS = 256;
  var VALUE_BYTES = 32768;
  var TOTAL_BYTES = 262144;
  var RECORD_BYTES = 393216;
  var SAVE_MS = 300;
  var PENDING = 5;
  var DONE = 20;
  var REF = /^[0-9a-f]{32}$/;
  var PROMPTS = {
    kept: "You have answers you have not sent. They stay on this device, and nobody else sees them. Leave this page?",
    unkept: "You have answers you have not sent, and this browser could not keep all of them. Leave this page?",
    signOut: "Signing out removes the answers you have not sent from this device. Sign out?"
  };

  function storage() {
    try { return window.localStorage || null; } catch (e) { return null; }
  }

  function byteLength(text) {
    if (typeof TextEncoder === "function") { return new TextEncoder().encode(text).length; }
    return text.length * 3;
  }

  var SHA_K = [];
  var SHA_H = [];
  (function () {
    for (var n = 2; SHA_K.length < 64; n++) {
      var prime = true;
      for (var d = 2; d * d <= n; d++) { if (n % d === 0) { prime = false; break; } }
      if (!prime) { continue; }
      if (SHA_H.length < 8) { SHA_H.push((Math.pow(n, 1 / 2) * 4294967296) | 0); }
      SHA_K.push((Math.pow(n, 1 / 3) * 4294967296) | 0);
    }
  })();

  function utf8(text) {
    if (typeof TextEncoder === "function") { return new TextEncoder().encode(text); }
    var encoded = encodeURIComponent(text);
    var out = [];
    for (var i = 0; i < encoded.length; i++) {
      if (encoded.charAt(i) === "%") {
        out.push(parseInt(encoded.substr(i + 1, 2), 16));
        i += 2;
      } else {
        out.push(encoded.charCodeAt(i));
      }
    }
    return out;
  }

  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }

  function sha256Hex(text) {
    var bytes = utf8(text);
    var length = bytes.length;
    var total = (((length + 8) >> 6) + 1) * 16;
    var words = [];
    for (var z = 0; z < total; z++) { words.push(0); }
    for (var i = 0; i < length; i++) { words[i >> 2] |= bytes[i] << (24 - (i % 4) * 8); }
    words[length >> 2] |= 0x80 << (24 - (length % 4) * 8);
    words[total - 2] = Math.floor(length / 536870912);
    words[total - 1] = (length * 8) | 0;
    var h = SHA_H.slice();
    var w = [];
    for (var block = 0; block < total; block += 16) {
      for (var t = 0; t < 64; t++) {
        if (t < 16) {
          w[t] = words[block + t];
        } else {
          var w15 = w[t - 15];
          var w2 = w[t - 2];
          w[t] = (w[t - 16] + (rotr(w15, 7) ^ rotr(w15, 18) ^ (w15 >>> 3)) + w[t - 7] +
            (rotr(w2, 17) ^ rotr(w2, 19) ^ (w2 >>> 10))) | 0;
        }
      }
      var a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], k = h[7];
      for (var r = 0; r < 64; r++) {
        var t1 = (k + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + SHA_K[r] + w[r]) | 0;
        var t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        k = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h[0] = (h[0] + a) | 0; h[1] = (h[1] + b) | 0; h[2] = (h[2] + c) | 0; h[3] = (h[3] + d) | 0;
      h[4] = (h[4] + e) | 0; h[5] = (h[5] + f) | 0; h[6] = (h[6] + g) | 0; h[7] = (h[7] + k) | 0;
    }
    return h.map(function (part) { return ("0000000" + (part >>> 0).toString(16)).slice(-8); }).join("");
  }

  function hash(text) {
    try { return sha256Hex(text).slice(0, 32); } catch (e) { return ""; }
  }

  function newest(map, limit) {
    var out = {};
    Object.keys(map).sort(function (a, b) { return map[b] - map[a] || (a < b ? -1 : 1); }).slice(0, limit)
      .forEach(function (key) { out[key] = map[key]; });
    return out;
  }

  function refs(raw, limit) {
    var out = {};
    var source = counters(raw);
    Object.keys(source).forEach(function (key) { if (REF.test(key)) { out[key] = source[key]; } });
    return newest(out, limit);
  }

  function sentOf(raw) {
    if (!raw || typeof raw !== "object" || typeof raw.at !== "number" || !isFinite(raw.at)) { return null; }
    var map = {};
    var source = raw.map && typeof raw.map === "object" ? raw.map : {};
    Object.keys(source).forEach(function (key) {
      if (key.length <= KEY_CHARS && typeof source[key] === "string" && REF.test(source[key])) { map[key] = source[key]; }
    });
    return { at: raw.at, map: map };
  }

  function sentNow(record, key, value) {
    var map = record.sent ? record.sent.map : null;
    return !!map && Object.prototype.hasOwnProperty.call(map, key) && map[key] === value;
  }

  function counters(raw) {
    var out = {};
    if (!raw || typeof raw !== "object") { return out; }
    Object.keys(raw).forEach(function (key) {
      if (key.length <= KEY_CHARS && typeof raw[key] === "number" && isFinite(raw[key])) { out[key] = raw[key]; }
    });
    return out;
  }

  function parse(raw) {
    var parsed = null;
    try { parsed = raw ? JSON.parse(raw) : null; } catch (e) { parsed = null; }
    var fields = {};
    var source = parsed && typeof parsed === "object" && parsed.fields && typeof parsed.fields === "object" ? parsed.fields : {};
    Object.keys(source).forEach(function (key) {
      var entry = source[key];
      if (key.length > KEY_CHARS || !entry || typeof entry.v !== "string" || typeof entry.rev !== "number" || !isFinite(entry.rev)) {
        return;
      }
      fields[key] = { v: entry.v, rev: entry.rev, at: Number(entry.at) || 0, deleted: entry.deleted === true };
    });
    var done = refs(parsed && parsed.done, DONE);
    var pending = refs(parsed && parsed.pending, PENDING);
    Object.keys(done).forEach(function (ref) { delete pending[ref]; });
    return { fields: fields, acked: counters(parsed && parsed.acked), pending: pending, done: done,
      sent: sentOf(parsed && parsed.sent) };
  }

  function newer(a, b) {
    if (a.at !== b.at) { return a.at > b.at; }
    if (a.rev !== b.rev) { return a.rev > b.rev; }
    if (a.deleted !== b.deleted) { return a.deleted; }
    return a.v > b.v;
  }

  function pick(mine, theirs) {
    if (!mine) { return theirs; }
    if (!theirs) { return mine; }
    return newer(theirs, mine) ? theirs : mine;
  }

  function highest(a, b) {
    var out = {};
    Object.keys(a).concat(Object.keys(b)).forEach(function (key) {
      out[key] = Math.max(a[key] || 0, b[key] || 0);
    });
    return out;
  }

  function prune(record) {
    Object.keys(record.acked).forEach(function (key) {
      if (!Object.prototype.hasOwnProperty.call(record.fields, key)) { delete record.acked[key]; }
    });
    record.done = newest(record.done, DONE);
    Object.keys(record.done).forEach(function (ref) { delete record.pending[ref]; });
    record.pending = newest(record.pending, PENDING);
    var tombs = Object.keys(record.fields).filter(function (key) { return record.fields[key].deleted; });
    tombs.sort(function (a, b) { return record.fields[a].at - record.fields[b].at; });
    tombs.slice(0, Math.max(tombs.length - FIELDS, 0)).forEach(function (key) { forget(record, key); });
    return record;
  }

  function forget(record, key) {
    delete record.fields[key];
    delete record.acked[key];
  }

  function same(a, b) {
    return !!a && !!b && a.rev === b.rev && a.at === b.at && a.deleted === b.deleted && a.v === b.v;
  }

  function merge(mine, theirs) {
    var fields = {};
    var acked = {};
    Object.keys(mine.fields).concat(Object.keys(theirs.fields)).forEach(function (key) {
      var a = mine.fields[key];
      var b = theirs.fields[key];
      fields[key] = pick(a, b);
      var confirmed = same(a, b) ? Math.max(mine.acked[key] || 0, theirs.acked[key] || 0) :
        (fields[key] === a ? mine.acked[key] : theirs.acked[key]) || 0;
      if (confirmed) { acked[key] = confirmed; }
    });
    var sent = theirs.sent && (!mine.sent || theirs.sent.at > mine.sent.at) ? theirs.sent : mine.sent;
    return prune({ fields: fields, acked: acked, pending: highest(mine.pending, theirs.pending),
      done: highest(mine.done, theirs.done), sent: sent });
  }

  function stored(record) {
    if (!record.sent) { return record; }
    var map = {};
    Object.keys(record.sent.map).forEach(function (key) {
      if (Object.prototype.hasOwnProperty.call(record.fields, key)) { map[key] = record.sent.map[key]; }
    });
    return { fields: record.fields, acked: record.acked, pending: record.pending, done: record.done,
      sent: { at: record.sent.at, map: map } };
  }

  function oldestTombstone(record) {
    var oldest = null;
    Object.keys(record.fields).forEach(function (key) {
      if (record.fields[key].deleted && (oldest === null || record.fields[key].at < record.fields[oldest].at)) { oldest = key; }
    });
    return oldest;
  }

  function copy(entry) {
    return { v: entry.v, rev: entry.rev, at: entry.at, deleted: entry.deleted };
  }

  function store(storageKey, reader, onChange, onSettled) {
    var born = Date.now();
    var record = prune(parse(read()));
    var sizes = {};
    var failed = {};
    var timer = 0;
    var gone = false;
    var quota = false;
    var dirty = false;
    var blocked = !storage();
    var overflow = false;
    var rejected = {};
    var hashes = {};

    function read() {
      var place = storage();
      try { return place ? place.getItem(storageKey) : null; } catch (e) { return null; }
    }

    function signedOutSince(value) {
      return (Number(value) || 0) >= born;
    }

    function signedOut() {
      var place = storage();
      try { return place ? signedOutSince(place.getItem(SIGNOUT + reader)) : false; } catch (e) { return false; }
    }

    function changed() {
      if (typeof onChange === "function") { onChange(); }
    }

    function drop() {
      if (timer) { window.clearTimeout(timer); timer = 0; }
      gone = true;
      record = { fields: {}, acked: {}, pending: {}, done: {}, sent: null };
      sizes = {};
      failed = {};
      rejected = {};
      quota = false;
      blocked = false;
      dirty = false;
      overflow = false;
      changed();
    }

    function ahead(stored) {
      return Object.keys(record.fields).some(function (key) {
        var mine = record.fields[key];
        var theirs = stored.fields[key];
        return !theirs || newer(mine, theirs);
      });
    }

    function save() {
      timer = 0;
      var place = storage();
      if (gone) { return; }
      if (!place) { blocked = true; changed(); return; }
      if (signedOut()) { drop(); return; }
      var merged = merge(record, parse(read()));
      var text = JSON.stringify(stored(merged));
      var oldest = oldestTombstone(merged);
      while (byteLength(text) > RECORD_BYTES && oldest !== null) {
        forget(merged, oldest);
        text = JSON.stringify(stored(merged));
        oldest = oldestTombstone(merged);
      }
      record = merged;
      sizes = {};
      overflow = byteLength(text) > RECORD_BYTES;
      if (!overflow) {
        try {
          if (Object.keys(merged.fields).length || Object.keys(merged.pending).length) {
            place.setItem(storageKey, text);
          } else {
            place.removeItem(storageKey);
          }
          quota = false;
          blocked = false;
          dirty = false;
        } catch (e) {
          var full = !!e && (e.name === "QuotaExceededError" || e.name === "NS_ERROR_DOM_QUOTA_REACHED" || e.code === 22);
          quota = full;
          blocked = !full;
        }
      }
      changed();
    }

    function schedule() {
      if (!timer && !gone) { timer = window.setTimeout(save, SAVE_MS); }
    }

    function size(key) {
      if (!Object.prototype.hasOwnProperty.call(sizes, key)) { sizes[key] = byteLength(key) + byteLength(record.fields[key].v); }
      return sizes[key];
    }

    function live() {
      var count = 0;
      var bytes = 0;
      Object.keys(record.fields).forEach(function (key) {
        if (!record.fields[key].deleted) { count++; bytes += size(key); }
      });
      return { count: count, bytes: bytes };
    }

    function put(key, value, deleted) {
      dirty = true;
      var entry = record.fields[key];
      record.fields[key] = { v: value, rev: (entry ? entry.rev : 0) + 1, at: Math.max(Date.now(), entry ? entry.at + 1 : 0), deleted: deleted };
      delete sizes[key];
      unfail(key);
      schedule();
    }

    function hashOf(key) {
      var value = record.fields[key].v;
      var memo = hashes[key];
      if (!memo || memo[0] !== value) { memo = hashes[key] = [value, hash(value)]; }
      return memo[1];
    }

    function isSent(key) {
      return sentNow(record, key, hashOf(key));
    }

    function refuse(key, reason, value) {
      failed[key] = reason;
      rejected[key] = value === undefined ? null : value;
      return reason;
    }

    function unfail(key) {
      delete failed[key];
      delete rejected[key];
    }

    function rejectedHash(key) {
      var value = rejected[key];
      if (value === null || value === undefined) { return ""; }
      return typeof value === "string" ? hash(value) : value.h;
    }

    window.addEventListener("storage", function (event) {
      if (gone) { return; }
      if (event.key === null || (event.key === SIGNOUT + reader && signedOutSince(event.newValue))) {
        drop();
        return;
      }
      if (event.key !== storageKey) { return; }
      var waiting = Object.keys(record.pending);
      record = merge(record, parse(event.newValue));
      sizes = {};
      if (ahead(parse(read()))) { schedule(); }
      var elsewhere = waiting.some(function (ref) { return !!record.done[ref]; });
      changed();
      if (elsewhere && typeof onSettled === "function") { onSettled(); }
    });

    return {
      get: function (key) {
        var entry = record.fields[key];
        return entry ? copy(entry) : null;
      },
      set: function (key, value) {
        if (gone) { return "refused"; }
        if (typeof key !== "string" || !key || typeof value !== "string") { return "refused"; }
        if (key.length > KEY_CHARS) { return refuse(key.slice(0, KEY_CHARS), "refused"); }
        var entry = record.fields[key];
        if (entry && !entry.deleted && entry.v === value) { unfail(key); return "kept"; }
        var bytes = byteLength(value);
        if (bytes > VALUE_BYTES) { return refuse(key, "full", value); }
        var now = live();
        var current = entry && !entry.deleted ? size(key) : 0;
        if ((!entry || entry.deleted) && now.count >= FIELDS) { return refuse(key, "full", value); }
        if (now.bytes - current + byteLength(key) + bytes > TOTAL_BYTES) { return refuse(key, "full", value); }
        put(key, value, false);
        return "kept";
      },
      clear: function (key) {
        var entry = record.fields[key];
        unfail(key);
        if (gone || !entry || entry.deleted) { return false; }
        put(key, "", true);
        prune(record);
        return true;
      },
      skip: function (key, digest) {
        if (gone || typeof key !== "string" || !key) { return; }
        refuse(key.slice(0, KEY_CHARS), "full", typeof digest === "string" && REF.test(digest) ? { h: digest } : null);
      },
      list: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) { out[key] = copy(record.fields[key]); });
        return out;
      },
      values: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) {
          if (!record.fields[key].deleted) { out[key] = record.fields[key].v; }
        });
        return out;
      },
      unacked: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) {
          if (record.fields[key].rev > (record.acked[key] || 0)) { out[key] = copy(record.fields[key]); }
        });
        return out;
      },
      since: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) { out[key] = [record.fields[key].rev, record.acked[key] || 0]; });
        return out;
      },
      load: function (incoming, since) {
        if (gone || !incoming || typeof incoming !== "object") { return null; }
        if (signedOut()) { drop(); return null; }
        var place = storage();
        if (place) { record = merge(record, parse(read())); }
        var before = since && typeof since === "object" ? since : null;
        var shown = {};
        var timed = false;
        Object.keys(record.fields).concat(Object.keys(incoming)).forEach(function (key) {
          if (key.length > KEY_CHARS || Object.prototype.hasOwnProperty.call(shown, key)) { return; }
          var mine = record.fields[key];
          var acked = record.acked[key] || 0;
          if (mine && mine.rev > acked) { return; }
          if (before) {
            var then = Object.prototype.hasOwnProperty.call(before, key) ? before[key] : [0, 0];
            if (then[0] !== (mine ? mine.rev : 0) || then[1] !== acked) { return; }
          }
          var raw = Object.prototype.hasOwnProperty.call(incoming, key) ? incoming[key] : null;
          if (!raw || typeof raw.v !== "string" || typeof raw.rev !== "number" || !isFinite(raw.rev)) {
            if (!mine || mine.deleted) { return; }
            record.fields[key] = { v: "", rev: mine.rev + 1, at: Math.max(Date.now(), mine.at + 1), deleted: true };
            record.acked[key] = mine.rev + 1;
            shown[key] = "";
            return;
          }
          var deleted = raw.deleted === true;
          var value = deleted ? "" : raw.v;
          if (mine && mine.v === value && mine.deleted === deleted) {
            if ((Number(raw.at) || 0) > mine.at) { mine.at = Number(raw.at); timed = true; }
            return;
          }
          var rev = mine ? Math.max(raw.rev, mine.rev + 1) : raw.rev;
          record.fields[key] = { v: value, rev: rev, at: Number(raw.at) || 0, deleted: deleted };
          record.acked[key] = rev;
          shown[key] = value;
        });
        sizes = {};
        prune(record);
        if (Object.keys(shown).length || timed) {
          dirty = true;
          save();
        }
        return Object.keys(shown).length ? shown : null;
      },
      ack: function (revs, sent) {
        Object.keys(revs || {}).forEach(function (key) {
          var entry = record.fields[key];
          var mine = sent && Object.prototype.hasOwnProperty.call(sent, key) ? sent[key] : null;
          if (!entry || !mine || typeof revs[key] !== "number" || revs[key] !== mine.rev || !same(entry, mine)) { return; }
          if (revs[key] > (record.acked[key] || 0)) { record.acked[key] = revs[key]; }
        });
        schedule();
      },
      key: function () { return storageKey; },
      pend: function (ref) {
        if (gone || typeof ref !== "string" || !REF.test(ref) || record.done[ref]) { return false; }
        record.pending[ref] = Date.now();
        prune(record);
        dirty = true;
        schedule();
        return true;
      },
      settle: function (ref) {
        if (gone || !Object.prototype.hasOwnProperty.call(record.pending, ref)) { return; }
        delete record.pending[ref];
        record.done[ref] = Date.now();
        prune(record);
        dirty = true;
        schedule();
      },
      pending: function () {
        return Object.keys(record.pending).map(function (ref) { return { ref: ref, at: record.pending[ref] }; });
      },
      known: function (map, issued, settled) {
        if (gone || !map || typeof map !== "object" || typeof issued !== "number") { return false; }
        if (record.sent && record.sent.at >= issued) { return false; }
        record.sent = sentOf({ at: issued, map: map });
        if (settled) {
          Object.keys(failed).forEach(function (key) {
            var digest = rejectedHash(key);
            if (digest && sentNow(record, key, digest)) { unfail(key); }
          });
        }
        dirty = true;
        schedule();
        return true;
      },
      dropPending: function () {
        var refs = Object.keys(record.pending);
        if (gone || !refs.length) { return; }
        refs.forEach(function (ref) { record.done[ref] = Date.now(); });
        prune(record);
        dirty = true;
        schedule();
      },
      allSent: function () {
        var live = Object.keys(record.fields).filter(function (key) {
          return !record.fields[key].deleted && record.fields[key].v !== "";
        });
        return live.length > 0 && !Object.keys(failed).length && live.every(isSent);
      },
      kept: function () {
        return Object.keys(record.fields).some(function (key) {
          return !record.fields[key].deleted && record.fields[key].v !== "";
        });
      },
      unsent: function () {
        if (Object.keys(failed).length > 0) { return true; }
        return Object.keys(record.fields).some(function (key) {
          var entry = record.fields[key];
          return !entry.deleted && entry.v !== "" && !isSent(key);
        });
      },
      status: function () {
        if (blocked) { return this.kept() ? "blocked" : ""; }
        if (quota) { return "quota"; }
        var reasons = Object.keys(failed).map(function (key) { return failed[key]; });
        if (overflow || reasons.indexOf("full") !== -1) { return "full"; }
        if (reasons.length) { return "refused"; }
        if (!this.kept()) { return ""; }
        return dirty ? "pending" : "kept";
      },
      gone: function () { return gone; },
      flush: function () {
        if (timer) { window.clearTimeout(timer); save(); }
      },
      wipe: drop
    };
  }

  function unsentIn(record) {
    return Object.keys(record.fields).some(function (key) {
      var entry = record.fields[key];
      return !entry.deleted && entry.v !== "" && !sentNow(record, key, hash(entry.v));
    });
  }

  function readerKeys(place, reader) {
    var keys = [];
    for (var i = place.length - 1; i >= 0; i--) {
      var key = place.key(i);
      if (key && key.indexOf(PREFIX) === 0 && key.slice(-(reader.length + 1)) === ":" + reader) { keys.push(key); }
    }
    return keys;
  }

  function unsentFor(reader, except) {
    var place = storage();
    if (!place || !reader) { return false; }
    try {
      return readerKeys(place, reader).some(function (key) { return key !== except && unsentIn(parse(place.getItem(key))); });
    } catch (e) {
      return false;
    }
  }

  function confirmSignOut(reader, current) {
    if (!(current && current.unsent()) && !unsentFor(reader, current ? current.key() : "")) { return true; }
    return window.confirm(PROMPTS.signOut);
  }

  function wipe(reader) {
    var place = storage();
    if (!place || !reader) { return; }
    try {
      readerKeys(place, reader).forEach(function (key) { place.removeItem(key); });
      place.setItem(SIGNOUT + reader, String(Date.now()));
    } catch (e) { return; }
  }

  window.AgnesDrafts = {
    PREFIX: PREFIX,
    PROMPTS: PROMPTS,
    unsentFor: unsentFor,
    confirmSignOut: confirmSignOut,
    FIELDS: FIELDS,
    VALUE_BYTES: VALUE_BYTES,
    hash: hash,
    store: store,
    wipe: wipe,
    byteLength: byteLength
  };
})();
