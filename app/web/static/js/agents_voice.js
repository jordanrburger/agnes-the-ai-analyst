(function (window, document) {
  'use strict';

  var KEYS = ['instructions', 'voice'];
  var esc = function (s) { return window.BuilderShell.esc(s); };
  var S = null;
  var gen = 0;
  var searchTimer = null;
  var hostCollapsed = function () { return true; };
  var SEARCH_DELAY_MS = 250;

  var MESSAGES = {
    twilio_number_taken: 'Another agent already answers this phone number.',
    agent_extensions_exhausted: 'Every agent extension on this instance is in use, so calls cannot be turned on for another agent.',
    prompt_bound_to_git: 'This agent\'s prompt is bound to a template-repo file; an admin must unbind it first.',
    artifact_not_found: 'That artifact no longer exists, or you cannot open it.',
    instructions_too_long: 'The artifact is too long to be an agent\'s instructions. Shorten it first.',
    instruction_artifact_owner_cannot_read: 'The agent\'s owner cannot read the artifact. Share it with them first.',
    instruction_artifact_unreadable: 'The artifact\'s published content could not be read right now. Try again; if it keeps failing, publish a new version.',
    artifacts_disabled: 'Artifacts are switched off on this instance.',
    requires_postgres_backend: 'This needs the Postgres app-state backend, which this instance does not run.',
    invalid_voice_settings: 'Check the voice name and the phone number. Write the number in international format, for example +420 followed by the number.'
  };

  var LANGUAGES = [['auto', 'Detect from the caller'], ['cs', 'Czech'], ['en', 'English']];

  function ApiError(status, body) {
    var d = (body && body.detail) || {};
    this.status = status;
    this.code = (typeof d === 'object' && !Array.isArray(d) && (d.error || d.code)) || (body && body.error) || '';
    this.message = (typeof d === 'object' && !Array.isArray(d) && d.message) || (typeof d === 'string' ? d : '');
  }

  function api(url, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return window.fetch(url, init).then(function (r) {
      if (r.status === 204) return null;
      return r.json().catch(function () { return null; }).then(function (body) {
        if (!r.ok) throw new ApiError(r.status, body);
        return body;
      });
    });
  }

  function errMsg(e, fallbackCode) {
    if (e instanceof ApiError) {
      if (e.status === 501 || e.code === 'requires_postgres_backend') return MESSAGES.requires_postgres_backend;
      if (MESSAGES[e.code]) return MESSAGES[e.code];
      if (e.status === 422 && fallbackCode && MESSAGES[fallbackCode]) return MESSAGES[fallbackCode];
      if (e.message) return e.message;
    }
    return 'Something went wrong. Try again.';
  }

  function readConfig() {
    var el = document.getElementById('ag-voice-config');
    if (!el) return {};
    try { return JSON.parse(el.textContent) || {}; } catch (_e) { return {}; }
  }

  function isOwner(a) { return !!a && a.mine === true; }

  function voiceAvailable() { return !!readConfig().available; }

  function blankPicker() { return { open: false, q: '', results: null, busy: false, err: '' }; }

  function voiceForm(v) {
    return {
      enabled: !!v.enabled,
      voice_name: v.voice_name || '',
      language_hint: v.language_hint || 'auto',
      twilio_number: v.twilio_number || '',
      require_pin: !!v.require_pin
    };
  }

  function open(a, o) {
    gen += 1;
    if (o && typeof o.isCollapsed === 'function') hostCollapsed = o.isCollapsed;
    S = null;
    if (!isOwner(a) || !a.id) return Promise.resolve();
    S = {
      agent: a,
      instr: undefined, instrErr: '', instrHidden: false, instrBusy: false, picker: blankPicker(),
      voice: undefined, voiceErr: '', voiceMsg: '', voiceHidden: false, voiceBusy: false, form: null
    };
    var g = gen;
    if (!voiceAvailable()) return Promise.resolve();
    return Promise.all([loadInstructions(g), loadVoice(g)]);
  }

  function close() {
    gen += 1;
    S = null;
    if (searchTimer) { window.clearTimeout(searchTimer); searchTimer = null; }
  }

  function agentUrl(suffix) {
    return '/api/v1/agents/' + encodeURIComponent(S.agent.id) + suffix;
  }

  function loadInstructions(g) {
    return api(agentUrl('/instruction-artifact')).then(function (res) {
      if (g !== gen || !S) return;
      S.instr = res;
      S.instrErr = '';
      refresh('instructions');
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.instr = null;
      if (e instanceof ApiError && (e.status === 501 || e.status === 404)) S.instrHidden = true;
      else S.instrErr = errMsg(e);
      refresh('instructions');
    });
  }

  function loadVoice(g) {
    return api(agentUrl('/voice-settings')).then(function (res) {
      if (g !== gen || !S) return;
      S.voice = res;
      S.form = voiceForm(res);
      S.voiceErr = '';
      refresh('voice');
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.voice = null;
      if (e instanceof ApiError && e.status === 404) S.voiceHidden = true;
      else S.voiceErr = errMsg(e);
      refresh('voice');
    });
  }

  function editorsHtml(editors) {
    if (!editors || !editors.length) return '';
    var names = editors.map(function (ed) {
      return esc(ed.name) + (ed.kind === 'group' ? ' <em>(group)</em>' : '');
    });
    return '<div class="ag-row-desc">Who can change how this agent behaves: ' + names.join(', ') + '</div>';
  }

  function resultsHtml() {
    var p = S.picker;
    if (p.err) return '<div class="ag-sch-err">' + esc(p.err) + '</div>';
    if (p.results === null) return p.busy ? '<p class="ag-row-desc">Searching…</p>' : '';
    if (!p.results.length) return '<p class="ag-row-desc">No artifact matches.</p>';
    return p.results.map(function (r) {
      var owner = r.owner_name || r.owner_email || '';
      return '<div class="ag-row">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + esc(r.title || 'Untitled') + '</div>' +
          (owner ? '<div class="ag-row-desc">' + esc(owner) + '</div>' : '') +
        '</div>' +
        '<button type="button" class="cc-btn" data-vi-pick="' + esc(r.id) + '"' + (S.instrBusy ? ' disabled' : '') + '>Use</button>' +
      '</div>';
    }).join('');
  }

  function pickerHtml() {
    return '<label class="ag-field"><span>Find an artifact</span>' +
        '<input type="text" data-vi-q value="' + esc(S.picker.q) + '" placeholder="Search by title" autocomplete="off" maxlength="200"></label>' +
      '<div data-vi-results>' + resultsHtml() + '</div>' +
      (S.instr && S.instr.artifact_id
        ? '<div class="ag-sch-foot"><button type="button" class="cc-btn" data-vi-cancel>Cancel</button></div>'
        : '');
  }

  function boundHtml(st) {
    var title = st.title ? esc(st.title) : 'An artifact you cannot open';
    return '<div class="ag-row">' +
        '<div class="ag-row-body">' +
          '<div class="ag-row-name">' + title + '</div>' +
          editorsHtml(st.editors) +
        '</div>' +
        '<button type="button" class="cc-btn" data-vi-change' + (S.instrBusy ? ' disabled' : '') + '>Change</button>' +
        '<button type="button" class="cc-btn ag-del-btn" data-vi-unbind' + (S.instrBusy ? ' disabled' : '') + '>Stop using it</button>' +
      '</div>' +
      (st.warning ? '<div class="ag-note ag-note--warn">' + esc(st.warning) + '</div>' : '');
  }

  function instructionsBody() {
    if (!S) return '';
    var st = S.instr;
    var inner;
    if (st === undefined) inner = '<p class="ag-row-desc">Loading…</p>';
    else if (st === null) inner = '';
    else if (st.source_mode === 'git') inner = '<div class="ag-note">' + esc(MESSAGES.prompt_bound_to_git) + '</div>';
    else if (st.artifact_id && !S.picker.open) inner = boundHtml(st);
    else inner = pickerHtml();
    return '<div class="ag-note">Anyone who can edit the artifact changes how this agent behaves. Its current version is read at the start of every chat and call; the prompt in Identity is not used while an artifact is set.</div>' +
      inner +
      '<div class="ag-sch-err"' + (S.instrErr ? '' : ' hidden') + '>' + esc(S.instrErr) + '</div>';
  }

  function instructionsSummary() {
    if (!S || S.instr === undefined) return '…';
    if (!S.instr || !S.instr.artifact_id) return 'Stored prompt';
    return S.instr.warning ? 'Unavailable' : 'From an artifact';
  }

  function usageHtml(v) {
    var u = v.usage || {};
    var l = v.limits || {};
    return '<div class="ag-row-desc">This month: ' + esc(u.calls_this_month || 0) + ' call' + (u.calls_this_month === 1 ? '' : 's') +
      ', ' + esc(u.minutes_this_month || 0) + ' of ' + esc(l.monthly_minutes || 0) + ' minutes.' +
      (u.active_calls ? ' On a call now: ' + esc(u.active_calls) + '.' : '') + '</div>' +
      '<div class="ag-row-desc">Up to ' + esc(l.max_concurrent_calls || 0) + ' calls at once, each up to ' +
      esc(l.max_call_minutes || 0) + ' minutes.</div>';
  }

  function vcardText(s) {
    return String(s).replace(/\\/g, '\\\\').replace(/\n/g, '\\n').replace(/([,;])/g, '\\$1');
  }

  function phoneLineHtml(v) {
    if (!v.extension) return '';
    var html = '<div class="ag-row-desc">Agent extension: <strong>' + esc(v.extension) + '</strong></div>';
    if (!v.dial_string) {
      return html + '<span class="ag-hint">Callers type this code after dialling the switchboard, once an admin sets one up.</span>';
    }
    return html +
      '<label class="ag-field"><span>Dial string</span>' +
        '<input type="text" readonly data-vv-dial value="' + esc(v.dial_string) + '"></label>' +
      '<span class="ag-hint">Callers dial the switchboard ' + esc(v.switchboard_number) + ' and type ' + esc(v.extension) +
        '. Saved in a contact, the dial string waits a few seconds and types the extension by itself.</span>' +
      '<div class="ag-sch-foot">' +
        '<button type="button" class="cc-btn" data-vv-copy>Copy dial string</button>' +
        '<button type="button" class="cc-btn" data-vv-vcard>Add to contacts</button>' +
      '</div>';
  }

  function copyDial() {
    var dial = S.voice && S.voice.dial_string;
    if (!dial) return;
    var done = function () { S.voiceMsg = 'Copied.'; refresh('voice'); };
    if (window.navigator.clipboard && window.navigator.clipboard.writeText) {
      window.navigator.clipboard.writeText(dial).then(done, function () {});
    }
  }

  function downloadVcard() {
    var v = S.voice;
    if (!v || !v.dial_string) return;
    var name = S.agent.name || S.agent.slug || 'Agent';
    var card = [
      'BEGIN:VCARD',
      'VERSION:3.0',
      'FN:' + vcardText(name),
      'N:' + vcardText(name) + ';;;;',
      'TEL;TYPE=VOICE:' + v.dial_string,
      'NOTE:' + vcardText('Agent extension ' + v.extension + ' on ' + v.switchboard_number),
      'END:VCARD'
    ].join('\r\n') + '\r\n';
    var url = window.URL.createObjectURL(new window.Blob([card], { type: 'text/vcard' }));
    var link = document.createElement('a');
    link.href = url;
    link.download = (S.agent.slug || 'agent') + '.vcf';
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(function () { window.URL.revokeObjectURL(url); }, 1000);
  }

  function voiceBody() {
    if (!S) return '';
    var notReady = readConfig().ready ? '' :
      '<div class="ag-note ag-note--warn">Calls are switched on, but an admin still has to finish setting them up. Until then nobody sees the Call button.</div>';
    if (S.voice === undefined) return notReady + '<p class="ag-row-desc">Loading…</p>';
    if (S.voice === null) {
      return notReady + '<div class="ag-sch-err"' + (S.voiceErr ? '' : ' hidden') + '>' + esc(S.voiceErr) + '</div>';
    }
    var f = S.form;
    var opt = function (pair) {
      return '<option value="' + esc(pair[0]) + '"' + (f.language_hint === pair[0] ? ' selected' : '') + '>' + esc(pair[1]) + '</option>';
    };
    return notReady +
      '<label class="ag-sch-en"><input type="checkbox" data-vv-field="enabled"' + (f.enabled ? ' checked' : '') + '> People can call this agent</label>' +
      '<label class="ag-field"><span>Voice <em>— optional</em></span>' +
        '<input type="text" data-vv-field="voice_name" value="' + esc(f.voice_name) + '" placeholder="Instance default" maxlength="64" autocomplete="off"></label>' +
      '<label class="ag-field"><span>Language</span><select data-vv-field="language_hint">' +
        LANGUAGES.map(opt).join('') + '</select></label>' +
      '<label class="ag-field"><span>Phone number <em>— optional</em></span>' +
        '<input type="text" inputmode="tel" data-vv-field="twilio_number" value="' + esc(f.twilio_number) + '" placeholder="+420…" maxlength="16" autocomplete="off"></label>' +
      '<span class="ag-hint">The number callers dial to reach this agent. Only people who registered their own number in their profile get through.</span>' +
      '<label class="ag-sch-en"><input type="checkbox" data-vv-field="require_pin"' + (f.require_pin ? ' checked' : '') + '> Ask phone callers for their personal PIN</label>' +
      '<span class="ag-hint">Callers set their PIN on their profile page. Browser calls do not ask for it.</span>' +
      phoneLineHtml(S.voice) +
      usageHtml(S.voice) +
      '<div class="ag-sch-foot" data-vv-foot' + (voicePending() ? '' : ' hidden') + '>' +
        '<span class="ag-hint">Not saved yet. Use Save at the top.</span>' +
        '<button type="button" class="cc-btn" data-vv-revert' + (S.voiceBusy ? ' disabled' : '') + '>Revert</button>' +
      '</div>' +
      '<span class="ag-hint" data-vv-msg' + (S.voiceMsg ? '' : ' hidden') + '>' + esc(S.voiceMsg) + '</span>' +
      '<div class="ag-sch-err"' + (S.voiceErr ? '' : ' hidden') + '>' + esc(S.voiceErr) + '</div>';
  }

  function voiceSummary() {
    if (!S || S.voice === undefined) return '…';
    if (!S.voice) return 'Unavailable';
    return S.voice.enabled ? (S.voice.twilio_number ? 'On · ' + S.voice.twilio_number : 'On') : 'Off';
  }

  var DEFS = {
    instructions: {
      title: 'Instructions from artifact', note: 'where its instructions come from',
      sub: 'Let an artifact\'s current version be this agent\'s instructions, in chat and in calls.',
      body: instructionsBody, summary: instructionsSummary
    },
    voice: {
      title: 'Voice calls', note: 'how people call it',
      sub: 'Let people call this agent from its card or by phone, and see how much it is called.',
      body: voiceBody, summary: voiceSummary
    }
  };

  function visible(key) {
    if (!S || !voiceAvailable()) return false;
    if (key === 'instructions') return !S.instrHidden;
    return !S.voiceHidden;
  }

  function sectionsHtml(a, firstNo, isNew) {
    if (isNew || !isOwner(a) || !a.id) return { html: '', count: 0 };
    if (!S || S.agent.id !== a.id) open(a);
    else S.agent = a;
    var no = firstNo;
    var html = '';
    KEYS.forEach(function (key) {
      if (!visible(key)) return;
      var d = DEFS[key];
      html += window.BuilderShell.section({
        key: key, no: no, title: d.title, note: d.note, sub: d.sub,
        summary: d.summary(),
        body: '<div data-av-body="' + key + '">' + d.body() + '</div>',
        collapsed: !!hostCollapsed(key)
      });
      no += 1;
    });
    return { html: html, count: no - firstNo };
  }

  function refresh(key) {
    var sec = document.querySelector('[data-sec="' + key + '"]');
    if (!S || !visible(key)) {
      if (sec) sec.hidden = true;
      return;
    }
    var body = document.querySelector('[data-av-body="' + key + '"]');
    if (body) body.innerHTML = DEFS[key].body();
    var sum = sec && sec.querySelector('.ag-sec-sum');
    if (sum) sum.textContent = DEFS[key].summary();
  }

  function refreshResults() {
    var box = document.querySelector('[data-vi-results]');
    if (box) box.innerHTML = resultsHtml();
  }

  function search() {
    if (!S) return;
    var p = S.picker;
    var q = p.q.trim();
    var g = gen;
    var url = '/api/artifacts?view=all&include_trashed=false&limit=20' + (q ? '&q=' + encodeURIComponent(q) : '');
    p.busy = true; p.err = ''; refreshResults();
    api(url).then(function (res) {
      if (g !== gen || !S || S.picker !== p || p.q.trim() !== q) return;
      p.busy = false;
      p.results = ((res && res.data) || []).filter(function (r) { return r.status !== 'trashed'; });
      refreshResults();
    }).catch(function (e) {
      if (g !== gen || !S || S.picker !== p) return;
      p.busy = false;
      p.results = null;
      p.err = e instanceof ApiError && (e.status === 404 || e.status === 403) ? MESSAGES.artifacts_disabled : errMsg(e);
      refreshResults();
    });
  }

  function openPicker() {
    S.picker = blankPicker();
    S.picker.open = true;
    S.instrErr = '';
    refresh('instructions');
    search();
  }

  function bind(artifactId) {
    var g = gen;
    S.instrBusy = true; S.instrErr = ''; refreshResults();
    api(agentUrl('/instruction-artifact'), { method: 'PUT', body: { artifact_id: artifactId } }).then(function (res) {
      if (g !== gen || !S) return;
      S.instrBusy = false; S.instr = res; S.picker = blankPicker(); refresh('instructions');
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.instrBusy = false; S.instrErr = errMsg(e); refresh('instructions');
    });
  }

  function unbind() {
    var g = gen;
    S.instrBusy = true; S.instrErr = ''; refresh('instructions');
    api(agentUrl('/instruction-artifact'), { method: 'DELETE' }).then(function () {
      if (g !== gen || !S) return;
      S.instrBusy = false; S.picker = blankPicker();
      return loadInstructions(g);
    }).catch(function (e) {
      if (g !== gen || !S) return;
      S.instrBusy = false; S.instrErr = errMsg(e); refresh('instructions');
    });
  }

  function voiceBodyOf(f) {
    return {
      enabled: !!f.enabled,
      voice_name: f.voice_name.trim() || null,
      language_hint: f.language_hint,
      twilio_number: f.twilio_number.replace(/[\s()-]/g, '') || null,
      require_pin: !!f.require_pin
    };
  }

  function voicePending() {
    if (!S || !S.voice || !S.form) return false;
    return JSON.stringify(voiceBodyOf(S.form)) !== JSON.stringify(voiceBodyOf(voiceForm(S.voice)));
  }

  function pending() {
    return voicePending() ? [{ key: 'voice', title: 'Calls' }] : [];
  }

  function commit() {
    if (!voicePending()) return Promise.resolve([]);
    return saveVoice().then(function (ok) { return ok ? [] : ['voice']; });
  }

  function saveVoice() {
    var body = voiceBodyOf(S.form);
    var g = gen;
    S.voiceBusy = true; S.voiceErr = ''; S.voiceMsg = ''; refresh('voice');
    return api(agentUrl('/voice-settings'), { method: 'PUT', body: body }).then(function (res) {
      if (g !== gen || !S) return false;
      S.voiceBusy = false; S.voice = res; S.form = voiceForm(res);
      S.agent.voice_enabled = !!res.enabled;
      refresh('voice');
      return true;
    }).catch(function (e) {
      if (g !== gen || !S) return false;
      S.voiceBusy = false; S.voiceErr = errMsg(e, 'invalid_voice_settings'); refresh('voice');
      return false;
    });
  }

  document.addEventListener('click', function (ev) {
    if (!S || !ev.target.closest) return;
    var t = ev.target.closest('[data-vi-pick],[data-vi-change],[data-vi-cancel],[data-vi-unbind],[data-vv-revert],[data-vv-copy],[data-vv-vcard]');
    if (!t || t.disabled) return;
    if (t.hasAttribute('data-vv-copy')) copyDial();
    else if (t.hasAttribute('data-vv-vcard')) downloadVcard();
    else if (t.hasAttribute('data-vi-pick')) bind(t.getAttribute('data-vi-pick'));
    else if (t.hasAttribute('data-vi-change')) openPicker();
    else if (t.hasAttribute('data-vi-cancel')) { S.picker = blankPicker(); S.instrErr = ''; refresh('instructions'); }
    else if (t.hasAttribute('data-vi-unbind')) unbind();
    else if (t.hasAttribute('data-vv-revert')) { S.form = voiceForm(S.voice); S.voiceErr = ''; refresh('voice'); }
  });

  function onField(ev) {
    if (!S || !ev.target.getAttribute) return;
    if (ev.target.hasAttribute('data-vi-q')) {
      if (S.picker.q === ev.target.value) return;
      S.picker.q = ev.target.value;
      if (searchTimer) window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(function () { searchTimer = null; search(); }, SEARCH_DELAY_MS);
      return;
    }
    var field = ev.target.getAttribute('data-vv-field');
    if (!field || !S.form || !Object.prototype.hasOwnProperty.call(S.form, field)) return;
    S.form[field] = field === 'enabled' || field === 'require_pin' ? !!ev.target.checked : ev.target.value;
    if (S.voiceMsg) {
      S.voiceMsg = '';
      var msg = document.querySelector('[data-vv-msg]');
      if (msg) msg.hidden = true;
    }
    var foot = document.querySelector('[data-vv-foot]');
    if (foot) foot.hidden = !voicePending();
  }
  document.addEventListener('input', onField);
  document.addEventListener('change', onField);

  window.AgentVoice = {
    KEYS: KEYS,
    open: open,
    close: close,
    sectionsHtml: sectionsHtml,
    pending: pending,
    commit: commit
  };
})(window, document);
