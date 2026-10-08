import { TONES, kindStyle } from './kinds'

export function KindTile({
  kind,
  targetType,
  size,
  glyph,
  radius,
  dimmed = false,
}: {
  kind: string
  targetType?: string | null
  size: number
  glyph: number
  radius: number
  dimmed?: boolean
}) {
  const { Icon, tone } = kindStyle(kind, targetType)
  return (
    <span
      aria-hidden
      data-kind-tile
      style={{
        ...TONES[tone],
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
    </span>
  )
}
