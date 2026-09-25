/* mcp_status.js — the single connected/needs-auth/needs-setup/error/disabled
   read on an MCP source row. Shared by the sources list and the source
   Detail page's status strip so the two can never disagree about what
   state a source is in (the same status-pill vocabulary the badge itself
   also gets from — see css/mcp_status.css). */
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
