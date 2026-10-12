import type { CSSProperties } from 'react'

export const DOMAIN: CSSProperties = {
  fontSize: 'var(--text-xs)',
  fontWeight: 'var(--font-semibold)',
  background: 'var(--ds-surface-dim)',
  color: 'var(--ds-text-secondary)',
  padding: '2px 8px',
  borderRadius: 'var(--radius-full)',
  whiteSpace: 'nowrap',
}

export const META: CSSProperties = {
  color: 'var(--ds-text-muted)',
  fontSize: 'var(--text-xs)',
}

export const META_END: CSSProperties = { ...META, marginLeft: 'auto' }

export const HEAD: CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 'var(--space-2)',
}

export const PAYLOAD: CSSProperties = {
  background: 'var(--ds-bg)',
  border: '1px solid var(--ds-border-light)',
  borderRadius: 'var(--radius-md)',
  padding: 'var(--space-2) var(--space-3)',
  fontFamily: 'var(--ds-font-mono)',
  fontSize: 'var(--text-xs)',
  color: 'var(--ds-text-secondary)',
  whiteSpace: 'pre-wrap',
  margin: 'var(--space-2) 0',
  maxHeight: 320,
  overflow: 'auto',
}

export const ACTIONS: CSSProperties = {
  display: 'flex',
  gap: 'var(--space-2)',
  justifyContent: 'flex-end',
}

export const STATUS: CSSProperties = {
  fontSize: 'var(--text-xs)',
  fontWeight: 'var(--font-semibold)',
}
