import type { Column } from '../../patterns'
import { computeStatus, fmtAbs, initialsFor, relTime, statusTooltip, SEVEN_DAYS_MS } from './status'
import type { AdminToken, TokenStatus } from './types'

const STATUS_INFO: Record<TokenStatus, { cls: string; label: string; aria: string }> = {
  active: { cls: 'status-active', label: 'active', aria: 'active token' },
  expiring: { cls: 'status-expiring', label: 'expiring', aria: 'token expiring soon' },
  expired: { cls: 'status-expired', label: 'expired', aria: 'expired token' },
  revoked: { cls: 'status-revoked', label: 'revoked', aria: 'revoked token' },
}

function ownerEmailOf(t: AdminToken): string {
  return t.user_email || t.user_id || '—'
}

function StatusPill({ status }: { status: TokenStatus }) {
  const info = STATUS_INFO[status]
  return (
    <span className={'status-pill ' + info.cls} aria-label={info.aria}>
      <span className="pill-dot" aria-hidden="true" />
      {info.label}
    </span>
  )
}

function Owner({ t }: { t: AdminToken }) {
  const email = ownerEmailOf(t)
  return (
    <span className="token-main">
      <span className="avatar-sm" aria-hidden="true">
        {initialsFor(email)}
      </span>
      <span className="owner-email">{email}</span>
    </span>
  )
}

/** The `expPart` branch of `renderCard` — revoked wins outright, then
    expired/expiring/plain "Expires …", then "No expiry" for a token with no
    `expires_at` at all. */
function ExpiryPart({ t, now }: { t: AdminToken; now: number }) {
  if (t.revoked_at) {
    return <span style={{ color: 'var(--ds-text-muted)' }}>Revoked {relTime(t.revoked_at)}</span>
  }
  if (t.expires_at) {
    const exp = new Date(t.expires_at.replace(' ', 'T'))
    if (!isNaN(exp.getTime())) {
      const delta = exp.getTime() - now
      if (delta < 0) {
        return (
          <span style={{ color: 'var(--ds-accent-danger-ink)', fontWeight: 500 }}>
            Expired {relTime(t.expires_at)}
          </span>
        )
      }
      if (delta < SEVEN_DAYS_MS) {
        return (
          <span style={{ color: 'var(--ds-accent-warn-ink)', fontWeight: 500 }}>
            Expires {relTime(t.expires_at)}
          </span>
        )
      }
      return <>Expires {relTime(t.expires_at)}</>
    }
  }
  return <>No expiry</>
}

function TokenMeta({ t, now }: { t: AdminToken; now: number }) {
  return (
    <span className="token-meta">
      <span className="chip-mono">{t.prefix}&hellip;</span>
      <span aria-hidden="true"> &middot; </span>
      <span>Created {relTime(t.created_at)}</span>
      <span aria-hidden="true"> &middot; </span>
      <ExpiryPart t={t} now={now} />
    </span>
  )
}

/** The `token-usage`/`usage-main`/`usage-sub` block — "Never used" takes the
    main slot (muted), not an em-dash fallback (see the legacy comment on
    `renderCard`). */
function Usage({ t }: { t: AdminToken }) {
  if (!t.last_used_at) {
    return (
      <span className="token-usage never" title="never used">
        <span className="usage-main">Never used</span>
      </span>
    )
  }
  const title = fmtAbs(t.last_used_at) + (t.last_used_ip ? ' from ' + t.last_used_ip : '')
  return (
    <span className="token-usage" title={title}>
      <span className="usage-main">Last used {relTime(t.last_used_at)}</span>
      {t.last_used_ip && <span className="usage-sub">from {t.last_used_ip}</span>}
    </span>
  )
}

function TokenName({ t, status }: { t: AdminToken; status: TokenStatus }) {
  // Revoked reads struck-through, like the legacy `.is-revoked .token-name` —
  // applied to the text itself, since neither `Column` nor `IndexCards` gives
  // a cell renderer a hook onto its row's own `<tr>`/`<article>` (see the
  // route's top-of-file note for the rest of what that limits).
  const style = status === 'revoked' ? { textDecoration: 'line-through' } : undefined
  return (
    <span className="token-text">
      <span className="token-name" style={style} title={t.name}>
        {t.name}
      </span>
      <TokenMeta t={t} now={Date.now()} />
    </span>
  )
}

export const TOKEN_COLUMNS: Column<AdminToken>[] = [
  { id: 'owner', header: 'Owner', cell: (t) => <Owner t={t} /> },
  {
    id: 'name',
    header: 'Token',
    cell: (t) => <TokenName t={t} status={computeStatus(t, Date.now())} />,
  },
  { id: 'usage', header: 'Usage', cell: (t) => <Usage t={t} /> },
  {
    id: 'status',
    header: 'Status',
    cell: (t) => {
      const status = computeStatus(t, Date.now())
      return (
        <span title={statusTooltip(t, status)}>
          <StatusPill status={status} />
        </span>
      )
    },
  },
]

/** The Cards view — the legacy `.token-card`'s content in one flex row
    (`.token-card-body`, `admin_tokens.css`), the same pieces the table
    columns above render. `rowActions` (the Revoke button) lands in the
    card's own footer, exactly as in the table's Actions column. */
export function tokenCard(t: AdminToken) {
  const now = Date.now()
  const status = computeStatus(t, now)
  return (
    <div className="token-card-body">
      <Owner t={t} />
      <TokenName t={t} status={status} />
      <Usage t={t} />
      <span title={statusTooltip(t, status)}>
        <StatusPill status={status} />
      </span>
    </div>
  )
}

const TRASH_SVG = (
  <svg
    width="14"
    height="14"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={2}
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <polyline points="3 6 5 6 21 6" />
    <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
    <path d="M10 11v6" />
    <path d="M14 11v6" />
    <path d="M9 6V4a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2" />
  </svg>
)

/** `onRevoke` opens the confirm dialog (a state setter), like
    `mcp-sources.tsx`'s delete — never the mutation directly. */
export function tokenRowActions(
  t: AdminToken,
  onRevoke: (t: AdminToken) => void,
  disabled: boolean,
) {
  const email = ownerEmailOf(t)
  return (
    <button
      type="button"
      className="revoke-btn"
      disabled={disabled || Boolean(t.revoked_at)}
      aria-label={`Revoke token ${t.name} owned by ${email}`}
      title="Revoke token"
      onClick={() => onRevoke(t)}
    >
      {TRASH_SVG}
      <span>Revoke</span>
    </button>
  )
}
