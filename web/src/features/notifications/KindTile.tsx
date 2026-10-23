import { Wallet } from '@keboola/design/icons'
import { KindGlyph } from '../../patterns/KindGlyph'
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
  const { glyph: name, tone } = kindStyle(kind, targetType)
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
      {name === 'wallet' ? (
        <Wallet size={glyph} strokeWidth={1.75} aria-hidden />
      ) : (
        <KindGlyph kind={name} size={glyph} />
      )}
      {badge && (
        <span
          data-tile-badge
          style={{
            position: 'absolute',
            bottom: -4,
            right: -4,
            minWidth: 14,
            height: 14,
            padding: '0 4px',
            boxSizing: 'border-box',
            borderRadius: 999,
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 10,
            fontWeight: 600,
            lineHeight: 1,
            fontVariantNumeric: 'tabular-nums',
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-secondary)',
            border: '1px solid var(--ds-border)',
          }}
        >
          {badge}
        </span>
      )}
    </span>
  )
}
