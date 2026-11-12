import type { ReactNode } from 'react'

const QUOTE_STYLE = {
  margin: 0,
  padding: '8px 0 8px 12px',
  borderLeft: '3px solid var(--ds-border)',
  color: 'var(--ds-text-primary)',
  fontSize: 14,
  lineHeight: '20px',
  whiteSpace: 'pre-wrap',
} as const

export function Quote({ children }: { children: ReactNode }) {
  return <blockquote style={QUOTE_STYLE}>{children}</blockquote>
}
