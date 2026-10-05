(function (window) {
  'use strict';

  function sourceStatus(s) {
    if (!s.enabled) return { label: 'Disabled', cls: 'status-disabled' };
    if (s.url_policy_verdict && s.url_policy_verdict.verdict === 'would_refuse') {
      return { label: 'Error', cls: 'status-error' };
    }
    if ((s.tool_count || 0) > 0) return { label: 'Connected', cls: 'status-connected' };
    const auth = (s.auth_method || '').toLowerCase();
    if (auth === 'bearer' && !s.has_vault_secret) return { label: 'Needs auth', cls: 'status-needs-auth' };
    if (auth === 'oauth') return { label: 'Needs auth', cls: 'status-needs-auth' };
    return { label: 'Needs setup', cls: 'status-needs-setup' };
  }

  window.McpStatus = { sourceStatus: sourceStatus };
})(window);
