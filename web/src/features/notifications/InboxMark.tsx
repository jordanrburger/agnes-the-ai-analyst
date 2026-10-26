import { Wallet } from '@keboola/design/icons'
import { KindGlyph, KindTile, type KindTileProps } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { kindStyle } from './kinds'
import { KindTile as ClassicKindTile } from './KindTile'

export interface ClassicTile {
  size: number
  glyph: number
  radius: number
}

export function InboxMark({
  kind,
  targetType,
  size = 32,
  dimmed = false,
  badge,
  classic,
}: {
  kind: string
  targetType?: string | null
  size?: KindTileProps['size']
  dimmed?: boolean
  badge?: string
  classic?: ClassicTile
}) {
  const next = useLookNext()
  if (classic && !next)
    return (
      <ClassicKindTile
        kind={kind}
        targetType={targetType}
        size={classic.size}
        glyph={classic.glyph}
        radius={classic.radius}
        dimmed={dimmed}
        badge={badge}
      />
    )
  const { glyph, tone } = kindStyle(kind, targetType)
  if (glyph === 'wallet' || tone === 'neutral')
    return (
      <KindTile kind="group" size={size} dimmed={dimmed} badge={badge}>
        {glyph === 'wallet' ? (
          <Wallet size="100%" strokeWidth={1.75} aria-hidden />
        ) : (
          <KindGlyph kind={glyph} />
        )}
      </KindTile>
    )
  return <KindTile kind={glyph} tone={tone} size={size} dimmed={dimmed} badge={badge} />
}
