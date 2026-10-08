import { TONES, kindStyle } from './kinds'

export function KindTile({
  kind,
  targetType,
  size,
  glyph,
  radius,
  dimmed = false,
  badge,
}: {
  kind: string
  targetType?: string | null
  size: number
  glyph: number
  radius: number
  dimmed?: boolean
  badge?: string
}) {
  const { Icon, tone } = kindStyle(kind, targetType)
  return (
    <span
      aria-hidden
      data-kind-tile
      style={{
        ...TONES[tone],
        position: 'relative',
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        flex: '0 0 auto',
        width: size,
        height: size,
        borderRadius: radius,
        opacity: dimmed ? 0.7 : 1,
      }}
    >
      <Icon size={glyph} strokeWidth={1.75} aria-hidden />
      {badge && (
        <span
          data-tile-badge
          style={{
            position: 'absolute',
            top: -5,
            right: -7,
            minWidth: 16,
            height: 16,
            padding: '0 4px',
            boxSizing: 'border-box',
            borderRadius: 999,
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 10,
            fontWeight: 600,
            fontVariantNumeric: 'tabular-nums',
            background: 'var(--ds-text-primary)',
            color: 'var(--ds-surface)',
            border: '1px solid var(--ds-surface)',
          }}
        >
          {badge}
        </span>
      )}
    </span>
  )
}
