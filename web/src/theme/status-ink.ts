import type { CSSProperties } from 'react'

export type StatusTone = 'success' | 'warning' | 'info' | 'destructive' | 'neutral'

export const STATUS_INK: Record<StatusTone, CSSProperties> = {
  success: { color: 'var(--color-success)' },
  warning: { color: 'var(--color-warning)' },
  info: { color: 'var(--color-info)' },
  destructive: { color: 'var(--color-destructive)' },
  neutral: { color: 'var(--color-muted-foreground)' },
}
