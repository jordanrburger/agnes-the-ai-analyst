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
    return { fields: fields, acked: counters(parsed && parsed.acked), opened: counters(parsed && parsed.opened),
      server: counters(parsed && parsed.server) };
  }

  function newer(a, b) {
    if (a.rev !== b.rev) { return a.rev > b.rev; }
    if (a.at !== b.at) { return a.at > b.at; }
    if (a.deleted !== b.deleted) { return a.deleted; }
    return a.v > b.v;
  }

  function highest(a, b) {
    var out = {};
    Object.keys(a).concat(Object.keys(b)).forEach(function (key) {
      out[key] = Math.max(a[key] || 0, b[key] || 0);
    });
    return out;
  }

  function prune(record) {
    ["acked", "opened", "server"].forEach(function (name) {
      Object.keys(record[name]).forEach(function (key) {
        if (!Object.prototype.hasOwnProperty.call(record.fields, key)) { delete record[name][key]; }
      });
    });
    var tombs = Object.keys(record.fields).filter(function (key) { return record.fields[key].deleted; });
    tombs.sort(function (a, b) { return record.fields[a].at - record.fields[b].at; });
    tombs.slice(0, Math.max(tombs.length - FIELDS, 0)).forEach(function (key) { forget(record, key); });
    return record;
  }

  function forget(record, key) {
    delete record.fields[key];
    delete record.acked[key];
    delete record.opened[key];
    delete record.server[key];
  }

  function same(a, b) {
    return a.rev === b.rev && a.at === b.at && a.deleted === b.deleted && a.v === b.v;
  }

  function take(out, key, acked, server) {
    if (acked) { out.acked[key] = acked; }
    if (server) { out.server[key] = server; }
  }

  function merge(mine, theirs, typed) {
    var out = { fields: {}, acked: {}, opened: highest(mine.opened, theirs.opened), server: {} };
    Object.keys(mine.fields).concat(Object.keys(theirs.fields)).forEach(function (key) {
      if (Object.prototype.hasOwnProperty.call(out.fields, key)) { return; }
      var a = mine.fields[key];
      var b = theirs.fields[key];
      if (a && b && same(a, b)) {
        out.fields[key] = a;
        take(out, key, Math.max(mine.acked[key] || 0, theirs.acked[key] || 0),
          Math.max(mine.server[key] || 0, theirs.server[key] || 0));
        return;
      }
      if (a && b && typed && typed[key]) {
        out.fields[key] = a;
        take(out, key, mine.acked[key], mine.server[key]);
        return;
      }
      var side = !b || (a && !newer(b, a)) ? mine : theirs;
      out.fields[key] = side.fields[key];
      take(out, key, side.acked[key], side.server[key]);
    });
    return prune(out);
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

  function store(storageKey, reader, onChange) {
    var born = Date.now();
    var record = prune(parse(read()));
    var typed = {};
    var sizes = {};
    var failed = {};
    var timer = 0;
    var gone = false;
    var quota = false;
    var dirty = false;
    var blocked = !storage();
    var overflow = false;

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
      record = { fields: {}, acked: {}, opened: {}, server: {} };
      sizes = {};
      failed = {};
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
      var merged = merge(record, parse(read()), typed);
      var text = JSON.stringify(merged);
      var oldest = oldestTombstone(merged);
      while (byteLength(text) > RECORD_BYTES && oldest !== null) {
        forget(merged, oldest);
        text = JSON.stringify(merged);
        oldest = oldestTombstone(merged);
      }
      record = merged;
      sizes = {};
      overflow = byteLength(text) > RECORD_BYTES;
      if (!overflow) {
        try {
          if (Object.keys(merged.fields).length) { place.setItem(storageKey, text); } else { place.removeItem(storageKey); }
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
      typed[key] = true;
      var entry = record.fields[key];
      record.fields[key] = { v: value, rev: (entry ? entry.rev : 0) + 1, at: Date.now(), deleted: deleted };
      delete sizes[key];
      delete failed[key];
      schedule();
    }

    function refuse(key, reason) {
      failed[key] = reason;
      return reason;
    }

    window.addEventListener("storage", function (event) {
      if (gone) { return; }
      if (event.key === null || (event.key === SIGNOUT + reader && signedOutSince(event.newValue))) {
        drop();
        return;
      }
      if (event.key !== storageKey) { return; }
      record = merge(record, parse(event.newValue), typed);
      sizes = {};
      if (ahead(parse(read()))) { schedule(); }
      changed();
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
        if (entry && !entry.deleted && entry.v === value) { delete failed[key]; return "kept"; }
        var bytes = byteLength(value);
        if (bytes > VALUE_BYTES) { return refuse(key, "full"); }
        var now = live();
        var current = entry && !entry.deleted ? size(key) : 0;
        if ((!entry || entry.deleted) && now.count >= FIELDS) { return refuse(key, "full"); }
        if (now.bytes - current + byteLength(key) + bytes > TOTAL_BYTES) { return refuse(key, "full"); }
        put(key, value, false);
        return "kept";
      },
      clear: function (key) {
        var entry = record.fields[key];
        delete failed[key];
        if (gone || !entry || entry.deleted) { return false; }
        put(key, "", true);
        prune(record);
        return true;
      },
      skip: function (key) {
        if (!gone && typeof key === "string" && key) { refuse(key.slice(0, KEY_CHARS), "full"); }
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
      pending: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) {
          if (record.fields[key].rev > (record.acked[key] || 0)) {
            out[key] = copy(record.fields[key]);
            out[key].base = record.server[key] || 0;
          }
        });
        return out;
      },
      absorb: function (incoming, whole) {
        if (gone || !incoming || typeof incoming !== "object") { return false; }
        var keys = Object.keys(incoming);
        var changedValues = false;
        if (whole) {
          Object.keys(record.fields).forEach(function (key) {
            if (!Object.prototype.hasOwnProperty.call(incoming, key) && (record.server[key] || 0) > 0) { keys.push(key); }
          });
        }
        keys.forEach(function (key) {
          if (key.length > KEY_CHARS) { return; }
          var raw = incoming[key];
          var theirs = raw && typeof raw.v === "string" && typeof raw.rev === "number" && isFinite(raw.rev) ?
            { v: raw.deleted === true ? "" : raw.v, rev: raw.rev, at: Number(raw.at) || 0, deleted: raw.deleted === true } : null;
          var mine = record.fields[key];
          var known = record.server[key] || 0;
          if (!theirs) {
            if (mine && known > 0 && typed[key]) {
              if (mine.rev <= (record.acked[key] || 0)) { record.fields[key] = copy(mine); record.fields[key].rev = mine.rev + 1; }
            } else if (mine && known > 0) {
              if (!mine.deleted) { changedValues = true; }
              record.fields[key] = { v: "", rev: mine.rev + 1, at: Date.now(), deleted: true };
              record.acked[key] = mine.rev + 1;
            }
            delete record.server[key];
            return;
          }
          if (mine && theirs.rev <= known) { return; }
          if (mine && typed[key] && (mine.v !== theirs.v || mine.deleted !== theirs.deleted)) {
            record.fields[key] = { v: mine.v, rev: Math.max(mine.rev, theirs.rev) + 1, at: mine.at, deleted: mine.deleted };
            record.server[key] = theirs.rev;
            return;
          }
          var rev = mine ? Math.max(theirs.rev, mine.rev + 1) : theirs.rev;
          if (!mine || mine.v !== theirs.v || mine.deleted !== theirs.deleted) { changedValues = true; }
          record.fields[key] = { v: theirs.v, rev: rev, at: theirs.at, deleted: theirs.deleted };
          record.acked[key] = rev;
          record.server[key] = theirs.rev;
        });
        sizes = {};
        prune(record);
        dirty = true;
        schedule();
        changed();
        return changedValues;
      },
      ack: function (revs) {
        Object.keys(revs || {}).forEach(function (key) {
          if (!record.fields[key] || typeof revs[key] !== "number") { return; }
          if (revs[key] > (record.acked[key] || 0)) { record.acked[key] = revs[key]; }
          if (revs[key] > (record.server[key] || 0)) { record.server[key] = revs[key]; }
        });
        schedule();
      },
      markOpened: function (keys) {
        (Array.isArray(keys) ? keys : []).slice(0, FIELDS).forEach(function (key) {
          if (typeof key !== "string") { return; }
          delete failed[key];
          if (record.fields[key]) { record.opened[key] = record.fields[key].rev; }
        });
        schedule();
      },
      kept: function () {
        return Object.keys(record.fields).some(function (key) {
          return !record.fields[key].deleted && record.fields[key].v !== "";
        });
      },
      unsent: function () {
        return Object.keys(failed).length > 0 || unsentIn(record);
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
      return !entry.deleted && entry.v !== "" && entry.rev > (record.opened[key] || 0);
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

  function unsentFor(reader) {
    var place = storage();
    if (!place || !reader) { return false; }
    try {
      return readerKeys(place, reader).some(function (key) { return unsentIn(parse(place.getItem(key))); });
    } catch (e) {
      return false;
    }
  }

  function confirmSignOut(reader, current) {
    if (!(current && current.unsent()) && !unsentFor(reader)) { return true; }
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
    store: store,
    wipe: wipe,
    byteLength: byteLength
  };
})();
