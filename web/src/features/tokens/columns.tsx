import { StatusMark, type Column } from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { TOKEN_STATUS, computeStatus, fmtAbs, initialsFor, relTime, statusTooltip } from './status'
import {
  AVATAR,
  AVATAR_DELETED,
  CARD_BODY,
  CARD_STATUS,
  CHIP_MONO,
  NOWRAP,
  OWNER_EMAIL,
  REVOKE_BUTTON,
  REVOKE_BUTTON_DISABLED,
  STRUCK,
  TOKEN_MAIN,
  TOKEN_META,
  TOKEN_META_WRAP,
  TOKEN_NAME,
  TOKEN_TEXT,
  USAGE,
  USAGE_MAIN,
  USAGE_MAIN_NEVER,
  USAGE_SUB,
} from './styles'
import type { AdminToken, TokenStatus } from './types'
import { initialsAvatarsOn, PersonAvatar } from '../../patterns/PersonAvatar'

export function ownerEmailOf(t: AdminToken): string {
  return personLabel({ email: t.user_email, deleted: !t.user_email })
}

function StatusPill({ status }: { status: TokenStatus }) {
  return <StatusMark {...TOKEN_STATUS[status]} />
}

function Owner({ t }: { t: AdminToken }) {
  const email = ownerEmailOf(t)
  const deleted = !t.user_email
  return (
    <span className="token-main" style={TOKEN_MAIN}>
      {deleted ? (
        <span className="avatar-sm" style={AVATAR_DELETED} aria-hidden="true" />
      ) : initialsAvatarsOn() ? (
        <PersonAvatar aria-hidden user={{ email: t.user_email }} size={32} />
      ) : (
        <span className="avatar-sm" style={AVATAR} aria-hidden="true">
          {initialsFor(t.user_email)}
        </span>
      )}
      <span
        className="owner-email"
        style={t.revoked_at ? { ...OWNER_EMAIL, ...STRUCK } : OWNER_EMAIL}
        title={t.user_email ? undefined : t.user_id}
      >
        {deleted ? <StatusMark tone="unavailable" label={email} /> : email}
      </span>
    </span>
  )
}

function ExpiryPart({ t, now }: { t: AdminToken; now: number }) {
  if (t.revoked_at) {
    return <span style={{ color: 'var(--ds-text-muted)' }}>Revoked {relTime(t.revoked_at)}</span>
  }
  if (t.expires_at) {
    const exp = new Date(t.expires_at.replace(' ', 'T'))
    if (!isNaN(exp.getTime())) {
      if (exp.getTime() < now) return <>Expired {relTime(t.expires_at)}</>
      return <>Expires {relTime(t.expires_at)}</>
    }
  }
  return <>No expiry</>
}

function TokenMeta({ t, now, wrap }: { t: AdminToken; now: number; wrap?: boolean }) {
  return (
    <span className="token-meta" style={wrap ? TOKEN_META_WRAP : TOKEN_META}>
      <span className="chip-mono" style={CHIP_MONO}>
        {t.prefix}&hellip;
      </span>
      <span aria-hidden="true"> &middot; </span>
      <span style={wrap ? NOWRAP : undefined}>Created {relTime(t.created_at)}</span>
      <span aria-hidden="true"> &middot; </span>
      <span style={wrap ? NOWRAP : undefined}>
        <ExpiryPart t={t} now={now} />
      </span>
    </span>
  )
}

function Usage({ t }: { t: AdminToken }) {
  if (!t.last_used_at) {
    return (
      <span className="token-usage never" style={USAGE} title="never used">
        <span className="usage-main" style={USAGE_MAIN_NEVER}>
          Never used
        </span>
      </span>
    )
  }
  const title = fmtAbs(t.last_used_at) + (t.last_used_ip ? ' from ' + t.last_used_ip : '')
  return (
    <span className="token-usage" style={USAGE} title={title}>
      <span className="usage-main" style={USAGE_MAIN}>
        Last used {relTime(t.last_used_at)}
      </span>
      {t.last_used_ip && (
        <span className="usage-sub" style={USAGE_SUB}>
          from {t.last_used_ip}
        </span>
      )}
    </span>
  )
}

function TokenName({ t, wrap }: { t: AdminToken; wrap?: boolean }) {
  return (
    <span className="token-text" style={TOKEN_TEXT}>
      <span
        className="token-name"
        style={t.revoked_at ? { ...TOKEN_NAME, ...STRUCK } : TOKEN_NAME}
        title={t.name}
      >
        {t.name}
      </span>
      <TokenMeta t={t} now={Date.now()} wrap={wrap} />
    </span>
  )
}

export const TOKEN_COLUMNS: Column<AdminToken>[] = [
  { id: 'owner', header: 'Owner', cell: (t) => <Owner t={t} /> },
  {
    id: 'name',
    header: 'Token',
    cell: (t) => <TokenName t={t} />,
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

export function tokenCard(t: AdminToken) {
  const now = Date.now()
  const status = computeStatus(t, now)
  return (
    <div className="token-card-body" style={CARD_BODY}>
      <Owner t={t} />
      <TokenName t={t} wrap />
      <Usage t={t} />
      <span title={statusTooltip(t, status)} style={CARD_STATUS}>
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

export function tokenRowActions(
  t: AdminToken,
  onRevoke: (t: AdminToken) => void,
  pending: boolean,
) {
  const email = ownerEmailOf(t)
  return (
    <button
      type="button"
      className="revoke-btn"
      style={pending || t.revoked_at ? REVOKE_BUTTON_DISABLED : REVOKE_BUTTON}
      disabled={pending || Boolean(t.revoked_at)}
      aria-label={`Revoke token ${t.name} owned by ${email}`}
      title={t.revoked_at ? 'Already revoked' : 'Revoke token'}
      onClick={() => onRevoke(t)}
    >
      {TRASH_SVG}
      <span>Revoke</span>
    </button>
  )
}
