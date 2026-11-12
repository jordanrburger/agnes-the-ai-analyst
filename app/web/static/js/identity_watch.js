(function () {
  var MIN_GAP_MS = 15000;
  var lastCheckedAt = null;
  var found = null;
  var latest = 0;

  function changedIdentity(pageAccountId, me) {
    if (!pageAccountId || !me || !me.account_id) return null;
    if (String(me.account_id) === String(pageAccountId)) return null;
    return { accountId: String(me.account_id), email: me.email ? String(me.email) : '' };
  }

  function dueForCheck(lastAt, now) {
    return lastAt === null || now - lastAt >= MIN_GAP_MS;
  }

  function banner() {
    return document.querySelector('.identity-watch');
  }

  function fetchIdentity() {
    return fetch('/api/me', { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
  }

  function render(el, change) {
    var who = el.querySelector('[data-identity-watch-who]');
    if (who) who.textContent = change ? change.email || change.accountId : '';
    el.hidden = !change;
  }

  function check(force) {
    var el = banner();
    if (!el) return Promise.resolve(null);
    var now = Date.now();
    if (!force && !dueForCheck(lastCheckedAt, now)) return Promise.resolve(found);
    lastCheckedAt = now;
    var seq = ++latest;
    return fetchIdentity().then(function (me) {
      if (me && seq === latest) {
        found = changedIdentity(el.getAttribute('data-account-id'), me);
        render(el, found);
      }
      return found;
    });
  }

  window.AgnesIdentityWatch = { changedIdentity: changedIdentity, dueForCheck: dueForCheck, check: check };

  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') check(false);
  });
  window.addEventListener('focus', function () { check(false); });
  document.addEventListener('click', function (ev) {
    var target = ev.target && ev.target.closest ? ev.target.closest('[data-identity-watch-reload]') : null;
    if (target) window.location.reload();
  });
})();
