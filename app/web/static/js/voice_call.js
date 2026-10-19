(function (window, document) {
  'use strict';

  if (window.AgnesVoiceCall) return;

  var CAPTURE_RATE = 16000;
  var PLAYBACK_RATE = 24000;
  var MAX_UP_BYTES = 32 * 1024;
  var MAX_BUFFERED_BYTES = 256 * 1024;
  var PLAYBACK_LEAD_S = 0.05;
  var RING_HZ = 425;
  var RING_ON_S = 1;
  var RING_CYCLE_S = 4;
  var RING_CYCLES = 15;
  var RING_GAIN = 0.08;
  var RING_RAMP_S = 0.02;
  var ENDED_HIDE_MS = 8000;
  var PHONE_POLL_MS = 10000;
  var TERMINAL = { ended: true, failed: true, rejected: true };

  var MESSAGES = {
    line_busy: 'The line is busy, try again in a few minutes',
    instructions_not_accessible: 'You do not have access to this agent\'s instructions',
    voice_not_configured: 'Calls are not available on this instance right now',
    agent_voice_disabled: 'This agent does not take calls right now',
    agent_owner_deactivated: 'This agent is paused: its owner\'s account is deactivated',
    agent_paused: 'This agent is paused',
    instructions_unavailable: 'This agent\'s instructions are unavailable right now',
    instructions_too_long: 'This agent\'s instructions are too long to use in a call',
    requires_postgres_backend: 'Calls need the Postgres app-state backend, which this instance does not run',
    chat_access_denied: 'You do not have access to talk to this agent',
    agent_not_found: 'This agent no longer exists',
    microphone_denied: 'Microphone access is blocked. Allow it in the browser to call.',
    microphone_missing: 'No microphone was found',
    audio_unsupported: 'This browser cannot place calls',
    gateway_unavailable: 'Calls are not available right now, try again in a moment',
    ticket_expired: 'The call could not be connected, try again',
    refused: 'The call was refused',
    connection_lost: 'The connection was lost',
    generic: 'The call could not be connected'
  };

  var END_REASONS = {
    allowance_exhausted: 'Call ended: the time for this call ran out',
    provider_connect_timeout: 'The agent did not pick up, try again',
    provider_lost: 'The call dropped',
    lease_lost: 'The call dropped',
    gateway_lost: 'The call dropped'
  };

  var C = null;
  var presence = null;
  var ui = null;
  var config = null;
  var notConfigured = false;
  var tick = null;
  var hideTimer = null;
  var pollTimer = null;
  var restoring = false;
  var pendingEnd = null;

  function readConfig() {
    if (config) return config;
    var el = document.getElementById('ag-voice-config');
    try { config = el ? JSON.parse(el.textContent) || {} : {}; } catch (_e) { config = {}; }
    return config;
  }

  function available() {
    return !notConfigured && !!readConfig().ready;
  }

  function node(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  }

  function button(cls, text, handler) {
    var b = node('button', cls, text);
    b.type = 'button';
    b.addEventListener('click', handler);
    return b;
  }

  function bar() {
    if (ui) return ui;
    var root = node('div', 'vc-bar');
    root.hidden = true;
    root.setAttribute('role', 'region');
    root.setAttribute('aria-label', 'Call');
    var dot = node('span', 'vc-dot');
    dot.setAttribute('aria-hidden', 'true');
    var who = node('div', 'vc-who');
    var name = node('span', 'vc-name');
    var line = node('span', 'vc-line');
    var status = node('span', 'vc-status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    var timer = node('span', 'vc-timer');
    line.appendChild(status);
    line.appendChild(timer);
    who.appendChild(name);
    who.appendChild(line);
    var acts = node('div', 'vc-acts');
    var mute = button('vc-btn vc-mute', 'Mute', toggleMute);
    mute.setAttribute('aria-pressed', 'false');
    var hang = button('vc-btn vc-hangup', 'Hang up', hangup);
    var transcript = node('a', 'vc-btn vc-transcript', 'Open transcript');
    transcript.hidden = true;
    var close = button('vc-btn vc-close', 'Close', dismiss);
    acts.appendChild(mute);
    acts.appendChild(hang);
    acts.appendChild(transcript);
    acts.appendChild(close);
    root.appendChild(dot);
    root.appendChild(who);
    root.appendChild(acts);
    document.body.appendChild(root);
    ui = { root: root, name: name, status: status, timer: timer, mute: mute, hang: hang, transcript: transcript, close: close };
    return ui;
  }

  function clock(ms) {
    var total = Math.max(0, Math.floor(ms / 1000));
    var h = Math.floor(total / 3600);
    var m = Math.floor((total % 3600) / 60);
    var s = total % 60;
    var mm = (h && m < 10 ? '0' : '') + m;
    return (h ? h + ':' : '') + mm + ':' + (s < 10 ? '0' : '') + s;
  }

  function statusText(view) {
    if (view.phase === 'ended') return view.endText || 'Call ended';
    if (view.channel === 'phone') return view.phase === 'on_call' ? 'On a phone call' : 'Phone call connecting…';
    return view.phase === 'on_call' ? 'On a call' : 'Calling…';
  }

  function timerText(view) {
    if (view.phase === 'on_call' && view.connectedAt) return ' · ' + clock(Date.now() - view.connectedAt);
    if (view.phase === 'ended' && view.duration != null) return ' · ' + clock(view.duration);
    return '';
  }

  function current() {
    return C || presence;
  }

  function render() {
    var view = current();
    if (!view && !ui) return;
    var u = bar();
    if (!view) { u.root.hidden = true; return; }
    u.root.hidden = false;
    u.root.setAttribute('data-phase', view.phase);
    u.name.textContent = view.name || 'Agent';
    var text = statusText(view);
    if (u.status.textContent !== text) u.status.textContent = text;
    u.timer.textContent = timerText(view);
    var mine = view === C;
    var live = mine && view.phase !== 'ended';
    u.mute.hidden = !(mine && view.phase === 'on_call');
    u.mute.textContent = mine && view.muted ? 'Unmute' : 'Mute';
    u.mute.setAttribute('aria-pressed', mine && view.muted ? 'true' : 'false');
    u.hang.hidden = !live;
    var transcriptId = view.phase === 'ended' ? view.transcriptId : null;
    u.transcript.hidden = !transcriptId;
    if (transcriptId) u.transcript.href = '/chat?session=' + encodeURIComponent(transcriptId);
    u.close.hidden = view.phase !== 'ended';
  }

  function syncTick() {
    var view = current();
    var needed = !!view && view.phase === 'on_call';
    if (needed && !tick) tick = window.setInterval(render, 1000);
    if (!needed && tick) { window.clearInterval(tick); tick = null; }
  }

  function update() {
    render();
    syncTick();
  }

  function clearHide() {
    if (hideTimer) { window.clearTimeout(hideTimer); hideTimer = null; }
  }

  function scheduleHide() {
    clearHide();
    var view = current();
    if (view && view.transcriptId) return;
    hideTimer = window.setTimeout(dismiss, ENDED_HIDE_MS);
  }

  function dismiss() {
    clearHide();
    if (C && C.phase === 'ended') C = null;
    if (presence && presence.phase === 'ended') presence = null;
    update();
  }

  function toast(msg) {
    if (window.appToast) window.appToast({ kind: 'error', msg: msg });
  }

  function endText(state, reason) {
    if (reason && END_REASONS[reason]) return END_REASONS[reason];
    return state === 'failed' ? 'The call dropped' : 'Call ended';
  }

  function messageFor(err) {
    var code = err && err.code;
    if (code && MESSAGES[code]) return MESSAGES[code];
    if (err && err.name === 'NotAllowedError') return MESSAGES.microphone_denied;
    if (err && (err.name === 'NotFoundError' || err.name === 'OverconstrainedError')) return MESSAGES.microphone_missing;
    if (err && err.serverMessage) return err.serverMessage;
    return MESSAGES.generic;
  }

  function callError(status, body) {
    var detail = body && body.detail;
    var code = (detail && typeof detail === 'object' && (detail.error || detail.code)) || (body && body.error) || '';
    if (!code && status === 501) code = 'requires_postgres_backend';
    var err = new Error(code || 'call_refused');
    err.code = code;
    err.status = status;
    err.serverMessage = detail && typeof detail === 'object' && typeof detail.message === 'string' ? detail.message : '';
    return err;
  }

  function hideCallButtons() {
    var buttons = document.querySelectorAll('[data-ag-call]');
    for (var i = 0; i < buttons.length; i += 1) buttons[i].hidden = true;
  }

  function startRing(c) {
    var ctx = c.ctx;
    var osc = ctx.createOscillator();
    var gain = ctx.createGain();
    osc.frequency.value = RING_HZ;
    gain.gain.value = 0;
    osc.connect(gain);
    gain.connect(ctx.destination);
    var t0 = ctx.currentTime + PLAYBACK_LEAD_S;
    for (var i = 0; i < RING_CYCLES; i += 1) {
      var s = t0 + i * RING_CYCLE_S;
      gain.gain.setValueAtTime(0, s);
      gain.gain.linearRampToValueAtTime(RING_GAIN, s + RING_RAMP_S);
      gain.gain.setValueAtTime(RING_GAIN, s + RING_ON_S - RING_RAMP_S);
      gain.gain.linearRampToValueAtTime(0, s + RING_ON_S);
    }
    osc.start(t0);
    osc.stop(t0 + RING_CYCLES * RING_CYCLE_S);
    c.ring = { osc: osc, gain: gain };
  }

  function stopRing(c) {
    if (!c.ring) return;
    var ring = c.ring;
    c.ring = null;
    try {
      ring.gain.gain.cancelScheduledValues(0);
      ring.gain.gain.value = 0;
      ring.osc.stop();
    } catch (_e) { }
    try { ring.osc.disconnect(); ring.gain.disconnect(); } catch (_e) { }
  }

  function socketOpen(c) {
    return !!c.ws && c.ws.readyState === window.WebSocket.OPEN;
  }

  function sendJson(c, frame) {
    if (socketOpen(c)) c.ws.send(JSON.stringify(frame));
  }

  function sendAudio(c, buf) {
    if (C !== c || c.phase !== 'on_call' || !socketOpen(c)) return;
    if (!(buf instanceof ArrayBuffer) || !buf.byteLength) return;
    if (c.ws.bufferedAmount > MAX_BUFFERED_BYTES) return;
    c.ws.send(buf.byteLength > MAX_UP_BYTES ? buf.slice(0, MAX_UP_BYTES) : buf);
  }

  function startCapture(c) {
    var ctx = c.ctx;
    c.source = ctx.createMediaStreamSource(c.stream);
    c.capture = new window.AudioWorkletNode(ctx, 'agnes-voice-capture', {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      outputChannelCount: [1],
      channelCount: 1,
      channelCountMode: 'explicit',
      processorOptions: { targetRate: CAPTURE_RATE }
    });
    c.sink = ctx.createGain();
    c.sink.gain.value = 0;
    c.capture.port.onmessage = function (ev) { sendAudio(c, ev.data); };
    c.source.connect(c.capture);
    c.capture.connect(c.sink);
    c.sink.connect(ctx.destination);
  }

  function ack(c, mark) {
    if (C === c) sendJson(c, { type: 'ack', mark: mark });
  }

  function playChunk(c, data) {
    if (!(data instanceof ArrayBuffer) || data.byteLength < 4 || c.phase === 'ended') return;
    var mark = new DataView(data).getUint32(0, false);
    var samples = (data.byteLength - 4) >> 1;
    if (!samples) { ack(c, mark); return; }
    var pcm = new Int16Array(data, 4, samples);
    var ctx = c.ctx;
    var buffer = ctx.createBuffer(1, samples, PLAYBACK_RATE);
    var out = buffer.getChannelData(0);
    for (var i = 0; i < samples; i += 1) out[i] = pcm[i] / 32768;
    var src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(ctx.destination);
    var at = Math.max(ctx.currentTime + PLAYBACK_LEAD_S, c.playhead);
    var entry = { src: src, mark: mark, flushed: false };
    src.onended = function () {
      var idx = c.playing.indexOf(entry);
      if (idx >= 0) c.playing.splice(idx, 1);
      if (!entry.flushed) ack(c, mark);
    };
    c.playing.push(entry);
    src.start(at);
    c.playhead = at + buffer.duration;
  }

  function flushPlayback(c) {
    var playing = c.playing;
    c.playing = [];
    for (var i = 0; i < playing.length; i += 1) {
      playing[i].flushed = true;
      try { playing[i].src.stop(); } catch (_e) { }
      try { playing[i].src.disconnect(); } catch (_e) { }
    }
    c.playhead = c.ctx ? c.ctx.currentTime : 0;
  }

  function teardownAudio(c) {
    stopRing(c);
    if (c.ctx) flushPlayback(c);
    if (c.capture) { c.capture.port.onmessage = null; }
    [c.source, c.capture, c.sink].forEach(function (n) {
      if (n) { try { n.disconnect(); } catch (_e) { } }
    });
    if (c.stream) c.stream.getTracks().forEach(function (t) { t.stop(); });
    if (c.ctx && c.ctx.state !== 'closed') c.ctx.close().catch(function () { });
    c.source = c.capture = c.sink = null;
  }

  function finish(c, text, opts) {
    if (c.phase === 'ended') return;
    if (c.connectedAt) c.duration = Date.now() - c.connectedAt;
    c.phase = 'ended';
    c.endText = text;
    teardownAudio(c);
    if (opts && opts.hangup) sendJson(c, { type: 'hangup' });
    if (c.ws && c.ws.readyState <= window.WebSocket.OPEN) {
      try { c.ws.close(1000); } catch (_e) { }
    }
    if (C === c) {
      if (opts && opts.notConfigured) { notConfigured = true; hideCallButtons(); }
      update();
      scheduleHide();
    }
  }

  function pickUp(c) {
    if (c.phase !== 'ringing') return;
    stopRing(c);
    if (c.ctx && c.ctx.state === 'suspended') c.ctx.resume().catch(function () { });
    c.phase = 'on_call';
    c.connectedAt = Date.now();
    if (C === c) update();
  }

  function onFrame(c, frame) {
    if (!frame || typeof frame !== 'object') return;
    if (frame.type === 'state') {
      var state = frame.state || frame.value;
      if (state === 'connected') pickUp(c);
      else if (TERMINAL[state]) finish(c, endText(state, frame.reason || frame.end_reason));
    } else if (frame.type === 'flush') {
      flushPlayback(c);
    } else if (frame.type === 'error') {
      var code = frame.error || frame.code;
      finish(c, messageFor({ code: code, serverMessage: frame.message }), { notConfigured: code === 'voice_not_configured' });
    }
  }

  function onMessage(c, ev) {
    if (C !== c) return;
    if (typeof ev.data === 'string') {
      var frame = null;
      try { frame = JSON.parse(ev.data); } catch (_e) { return; }
      onFrame(c, frame);
      return;
    }
    playChunk(c, ev.data);
  }

  function onClose(c, ev) {
    c.ws = null;
    if (c.phase === 'ended') return;
    var code = ev && ev.code;
    var text;
    if (code === 4401) text = MESSAGES.ticket_expired;
    else if (code === 4403) text = MESSAGES.refused;
    else if (code === 4503) text = MESSAGES.gateway_unavailable;
    else if (c.phase === 'on_call' && (code === 1000 || code === 1001)) text = 'Call ended';
    else if (c.phase === 'on_call') text = MESSAGES.connection_lost;
    else text = MESSAGES.generic;
    finish(c, text);
  }

  function authFrame(ticket) {
    return JSON.stringify({ type: 'auth', ticket: ticket });
  }

  function hangUpOpenSocket(ws) {
    try { ws.send(JSON.stringify({ type: 'hangup' })); ws.close(1000); } catch (_e) { }
  }

  function openSocket(c, ticket) {
    var ws = new window.WebSocket(socketUrl(c.slug));
    ws.binaryType = 'arraybuffer';
    c.ws = ws;
    ws.onopen = function () {
      try { ws.send(authFrame(ticket)); } catch (_e) { }
      if (C !== c || c.phase === 'ended') { hangUpOpenSocket(ws); return; }
      try { startCapture(c); } catch (_e) { finish(c, MESSAGES.audio_unsupported, { hangup: true }); }
    };
    ws.onmessage = function (ev) { onMessage(c, ev); };
    ws.onclose = function (ev) { if (c.ws === ws || c.ws === null) onClose(c, ev); };
  }

  function socketUrl(slug) {
    var proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
    return proto + window.location.host + '/api/v1/agents/' + encodeURIComponent(slug) + '/voice';
  }

  function abandon(slug, ticket) {
    var ws;
    try { ws = new window.WebSocket(socketUrl(slug)); } catch (_e) { return; }
    ws.onopen = function () {
      try { ws.send(authFrame(ticket)); } catch (_e) { }
      hangUpOpenSocket(ws);
    };
  }

  function requestTicket(c) {
    return window.fetch('/api/v1/agents/' + encodeURIComponent(c.slug) + '/voice/ticket', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        lang: (window.navigator && window.navigator.language) || null,
        chat_session_id: c.chatSessionId || null
      })
    }).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) throw callError(r.status, body);
        if (!body || !body.ticket) throw callError(r.status, null);
        return body;
      });
    });
  }

  function supported() {
    var nav = window.navigator;
    return !!((window.AudioContext || window.webkitAudioContext) && window.AudioWorkletNode && window.WebSocket &&
      nav && nav.mediaDevices && nav.mediaDevices.getUserMedia);
  }

  function failEarly(slug, name, text) {
    clearHide();
    C = { phase: 'ended', slug: slug, name: name, channel: 'browser', endText: text, playing: [] };
    update();
    scheduleHide();
  }

  function start(slug, name, opts) {
    if (!slug) return false;
    if (C && C.phase !== 'ended') { toast('You are already on a call.'); return false; }
    if (presence && presence.phase !== 'ended') { toast('You are already on a phone call.'); return false; }
    if (!supported()) { failEarly(slug, name, MESSAGES.audio_unsupported); return false; }
    var Ctx = window.AudioContext || window.webkitAudioContext;
    var ctx;
    try { ctx = new Ctx({ latencyHint: 'interactive' }); } catch (_e) { failEarly(slug, name, MESSAGES.audio_unsupported); return false; }
    clearHide();
    presence = null;
    var c = {
      phase: 'ringing', slug: slug, name: name || slug, channel: 'browser', ctx: ctx,
      muted: false, playing: [], playhead: 0, callId: null, ws: null, ring: null,
      chatSessionId: (opts && opts.chatSessionId) || null
    };
    C = c;
    if (ctx.state === 'suspended') ctx.resume().catch(function () { });
    startRing(c);
    update();
    window.navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      video: false
    }).then(function (stream) {
      c.stream = stream;
      if (C !== c || c.phase === 'ended') { stream.getTracks().forEach(function (t) { t.stop(); }); return null; }
      return ctx.audioWorklet.addModule(readConfig().worklet_url).then(function () {
        if (C !== c || c.phase === 'ended') return null;
        return requestTicket(c);
      });
    }).then(function (ticket) {
      if (!ticket) return;
      if (C !== c || c.phase === 'ended') { abandon(c.slug, ticket.ticket); return; }
      c.callId = ticket.call_id || null;
      if (ticket.agent && ticket.agent.name) c.name = ticket.agent.name;
      openSocket(c, ticket.ticket);
    }).catch(function (err) {
      if (C !== c) return;
      finish(c, messageFor(err), { notConfigured: err && err.code === 'voice_not_configured' });
    });
    return true;
  }

  function hangup() {
    var c = C;
    if (!c || c.phase === 'ended') return;
    finish(c, 'Call ended', { hangup: true });
  }

  function toggleMute() {
    var c = C;
    if (!c || c.phase !== 'on_call' || !c.stream) return;
    c.muted = !c.muted;
    c.stream.getAudioTracks().forEach(function (t) { t.enabled = !c.muted; });
    render();
  }

  function stopPolling() {
    if (pollTimer) { window.clearInterval(pollTimer); pollTimer = null; }
  }

  function fetchCurrent() {
    return window.fetch('/api/v1/voice/calls/current', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : undefined; })
      .catch(function () { return undefined; });
  }

  function parseTime(value) {
    var t = value ? Date.parse(value) : NaN;
    return isNaN(t) ? null : t;
  }

  function endPresence(text) {
    if (!presence || presence.phase === 'ended') return;
    if (presence.connectedAt) presence.duration = Date.now() - presence.connectedAt;
    presence.phase = 'ended';
    presence.endText = text;
    stopPolling();
    update();
    scheduleHide();
  }

  function showPresence(call) {
    if (!call || call.channel === 'browser') return;
    if (C && C.phase !== 'ended') return;
    if (TERMINAL[call.state]) return;
    clearHide();
    C = null;
    var same = presence && presence.callId === call.call_id;
    presence = {
      callId: call.call_id,
      channel: 'phone',
      name: call.agent_name || (same && presence.name) || call.agent_slug || 'Agent',
      phase: call.state === 'connected' ? 'on_call' : 'ringing',
      connectedAt: parseTime(call.connected_at) || (same ? presence.connectedAt : null)
    };
    if (presence.phase === 'on_call' && !presence.connectedAt) presence.connectedAt = Date.now();
    update();
    if (!pollTimer) pollTimer = window.setInterval(pollPresence, PHONE_POLL_MS);
  }

  function pollPresence() {
    if (!presence || presence.phase === 'ended') { stopPolling(); return; }
    fetchCurrent().then(function (call) {
      if (call === undefined || !presence || presence.phase === 'ended') return;
      if (!call || call.call_id !== presence.callId) endPresence('Call ended');
      else showPresence(call);
    });
  }

  function attachTranscript(frame) {
    if (!frame.chat_session_id || !TERMINAL[frame.state]) return;
    var view = current();
    if (!view || view.callId !== frame.call_id) return;
    view.transcriptId = frame.chat_session_id;
    if (view.phase === 'ended') { clearHide(); update(); }
  }

  function onPresence(ev) {
    var frame = (ev && ev.detail) || {};
    if (!frame.call_id) return;
    var view = current();
    if (restoring && TERMINAL[frame.state] && frame.channel !== 'browser' && (!view || view.callId !== frame.call_id)) {
      pendingEnd = frame;
      return;
    }
    attachTranscript(frame);
    if (frame.channel === 'browser') {
      if (C && C.callId === frame.call_id && TERMINAL[frame.state]) finish(C, endText(frame.state, frame.end_reason));
      return;
    }
    if (TERMINAL[frame.state]) {
      if (presence && presence.callId === frame.call_id) endPresence(endText(frame.state, frame.end_reason));
      return;
    }
    if (presence && presence.callId === frame.call_id) {
      showPresence({
        call_id: frame.call_id, channel: frame.channel, state: frame.state,
        connected_at: frame.connected_at, agent_slug: frame.agent_slug
      });
      return;
    }
    fetchCurrent().then(function (call) {
      if (call && call.call_id === frame.call_id) showPresence(call);
    });
  }

  function applyPendingEnd() {
    var frame = pendingEnd;
    pendingEnd = null;
    if (!frame) return;
    var view = current();
    if (view && view.callId === frame.call_id) { onPresence({ detail: frame }); return; }
    if (view || !frame.chat_session_id) return;
    presence = {
      callId: frame.call_id,
      channel: 'phone',
      name: frame.agent_slug || 'Agent',
      phase: 'ended',
      endText: endText(frame.state, frame.end_reason),
      transcriptId: frame.chat_session_id
    };
    update();
  }

  function restore() {
    restoring = true;
    pendingEnd = null;
    return fetchCurrent().then(function (call) {
      restoring = false;
      if (call) showPresence(call);
      applyPendingEnd();
    });
  }

  function onPageHide() {
    var c = C;
    if (!c || c.phase === 'ended') return;
    sendJson(c, { type: 'hangup' });
    if (c.ws) { try { c.ws.close(1000); } catch (_e) { } }
  }

  window.addEventListener('agnes:voice-call', onPresence);
  window.addEventListener('pagehide', onPageHide);

  window.AgnesVoiceCall = {
    start: start,
    hangup: hangup,
    toggleMute: toggleMute,
    restore: restore,
    available: available,
    state: function () { var view = current(); return view ? view.phase : 'idle'; }
  };
})(window, document);
