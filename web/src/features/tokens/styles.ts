import type { CSSProperties } from 'react'
import type { TokenStatus } from './types'

const ELLIPSIS: CSSProperties = {
  display: 'block',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
}

export const TOKEN_MAIN: CSSProperties = {
  flex: '1 1 auto',
  minWidth: 0,
  display: 'flex',
  alignItems: 'center',
  gap: 12,
}

export const AVATAR: CSSProperties = {
  width: 32,
  height: 32,
  borderRadius: '50%',
  background: 'var(--ds-primary)',
  color: 'var(--ds-text-inverse)',
  fontSize: 12,
  fontWeight: 600,
  letterSpacing: '0.3px',
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  flexShrink: 0,
  textTransform: 'uppercase',
}

export const TOKEN_TEXT: CSSProperties = { minWidth: 0 }

export const TOKEN_NAME: CSSProperties = {
  ...ELLIPSIS,
  fontSize: 15,
  fontWeight: 600,
  color: 'var(--ds-text-primary)',
  lineHeight: 1.3,
}

export const TOKEN_META: CSSProperties = {
  ...ELLIPSIS,
  fontSize: 13,
  color: 'var(--ds-text-secondary)',
  lineHeight: 1.4,
  marginTop: 2,
}

export const NOWRAP: CSSProperties = { whiteSpace: 'nowrap' }

export const TOKEN_META_WRAP: CSSProperties = {
  ...TOKEN_META,
  whiteSpace: 'normal',
  overflow: 'visible',
}

export const CHIP_MONO: CSSProperties = {
  display: 'inline-block',
  padding: '1px 6px',
  background: 'var(--ds-surface-dim)',
  borderRadius: 4,
  fontFamily: 'var(--ds-font-mono)',
  fontSize: 11.5,
  color: 'var(--ds-text-secondary)',
  letterSpacing: '0.2px',
  margin: '0 2px',
}

export const USAGE: CSSProperties = {
  flex: '0 1 200px',
  minWidth: 0,
  display: 'flex',
  flexDirection: 'column',
  gap: 2,
}

export const USAGE_MAIN: CSSProperties = {
  ...ELLIPSIS,
  fontSize: 13,
  fontWeight: 500,
  color: 'var(--ds-text-primary)',
}

export const USAGE_MAIN_NEVER: CSSProperties = {
  ...USAGE_MAIN,
  fontWeight: 400,
  color: 'var(--ds-text-muted)',
}

export const USAGE_SUB: CSSProperties = {
  ...ELLIPSIS,
  fontSize: 11.5,
  color: 'var(--ds-text-secondary)',
}

export const CARD_BODY: CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  gap: '12px 20px',
  flexWrap: 'wrap',
}

export const FILTER_BAR: CSSProperties = { display: 'contents' }

const PILL: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '4px 10px',
  borderRadius: 999,
  fontSize: 11,
  fontWeight: 500,
  textTransform: 'uppercase',
  letterSpacing: '0.3px',
  whiteSpace: 'nowrap',
}

export const PILL_DOT: CSSProperties = {
  width: 7,
  height: 7,
  borderRadius: '50%',
  flexShrink: 0,
}

const PILL_TONES: Record<TokenStatus, { pill: CSSProperties; dot: string }> = {
  active: {
    pill: { background: 'var(--ds-accent-success-bg)', color: 'var(--ds-accent-success-ink)' },
    dot: 'var(--ds-accent-success-line)',
  },
  expiring: {
    pill: { background: 'var(--ds-accent-warn-bg)', color: 'var(--ds-accent-warn-ink)' },
    dot: 'var(--ds-accent-warn-line)',
  },
  expired: {
    pill: { background: 'var(--ds-accent-danger-bg)', color: 'var(--ds-accent-danger-ink)' },
    dot: 'var(--ds-accent-danger-line)',
  },
  revoked: {
    pill: { background: 'var(--ds-surface-dim)', color: 'var(--ds-text-secondary)' },
    dot: 'var(--ds-text-muted)',
  },
}

export function pillStyle(status: TokenStatus): CSSProperties {
  return { ...PILL, ...PILL_TONES[status].pill }
}

export function pillDotStyle(status: TokenStatus): CSSProperties {
  return { ...PILL_DOT, background: PILL_TONES[status].dot }
}

export const STRUCK: CSSProperties = {
  textDecoration: 'line-through',
  color: 'var(--ds-text-secondary)',
}

export const REVOKE_BUTTON: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  height: 32,
  padding: '0 14px',
  borderRadius: 8,
  fontFamily: 'inherit',
  fontSize: 13,
  fontWeight: 500,
  lineHeight: 1,
  background: 'transparent',
  color: 'var(--ds-accent-danger-ink)',
  border: '1px solid color-mix(in srgb, var(--ds-accent-danger-line) 35%, transparent)',
}

export const REVOKE_BUTTON_DISABLED: CSSProperties = {
  ...REVOKE_BUTTON,
  opacity: 0.4,
  cursor: 'not-allowed',
  borderColor: 'var(--ds-border)',
  color: 'var(--ds-text-muted)',
}
