import type { CSSProperties } from 'react'

export const T = {
  font: 'var(--ds-font)',
  text: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textMuted: 'var(--ds-text-muted)',
  surface: 'var(--ds-surface)',
  surfaceDim: 'var(--ds-surface-dim)',
  surfaceSunken: 'var(--ds-surface-sunken)',
  border: 'var(--ds-border)',
  borderLight: 'var(--ds-border-light)',
  primary: 'var(--ds-primary)',
  primaryLight: 'var(--ds-primary-light)',
  primaryInk: 'var(--ds-primary-ink)',
  link: 'var(--ds-text-link)',
  focus: 'var(--ds-focus-outline)',
  warnInk: 'var(--ds-warn-ink)',
  warnBg: 'var(--ds-warn-bg)',
  warnLine: 'var(--ds-warn-line)',
  successInk: 'var(--ds-accent-success-ink)',
  successBg: 'var(--ds-accent-success-bg)',
  infoInk: 'var(--ds-accent-info-ink)',
  infoBg: 'var(--ds-accent-info-bg)',
  agentInk: 'var(--ds-resource-agent-ink)',
  agentSoft: 'var(--ds-resource-agent-soft)',
  shadowSm: 'var(--ds-shadow-sm)',
  shadowMd: 'var(--ds-shadow-md)',
  radiusBtn: 'var(--ds-radius-btn)',
  radiusPill: 'var(--ds-radius-pill)',
  radiusLg: 'var(--ds-radius-lg)',
} as const

export const SPACE = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24 } as const
export const RADIUS = { item: 8, panel: 10 } as const

export const TYPE = {
  pageTitle: { fontSize: 22, lineHeight: '28px', fontWeight: 700, color: T.text },
  title: { fontSize: 14, lineHeight: '20px', fontWeight: 600, color: T.text },
  body: { fontSize: 13, lineHeight: '18px', color: T.textSecondary },
  meta: { fontSize: 12, lineHeight: '16px', color: T.textMuted },
  sectionLabel: {
    fontSize: 11,
    lineHeight: '16px',
    fontWeight: 600,
    letterSpacing: '0.02em',
    color: T.textMuted,
  },
} satisfies Record<string, CSSProperties>

export const ellipsis: CSSProperties = {
  minWidth: 0,
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
}

export const SIZES = {
  sidebar: 212,
  inspector: 320,
  headerMinHeight: 56,
  toolbarMinHeight: 44,
  sidebarItem: 32,
  avatar: 24,
} as const

export type ColumnsMode = 'full' | 'compact'

export function rowColumns(mode: ColumnsMode): CSSProperties {
  return {
    display: 'grid',
    columnGap: SPACE.md,
    gridTemplateColumns: mode === 'full' ? 'minmax(0,1fr) 120px 132px 96px' : 'minmax(0,1fr) 96px',
  }
}
