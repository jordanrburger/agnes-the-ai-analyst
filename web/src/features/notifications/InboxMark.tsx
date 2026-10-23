import { Wallet } from '@keboola/design/icons'
import { KindGlyph, KindTile, type KindTileProps } from '../../patterns'
import { kindStyle } from './kinds'

export function InboxMark({
  kind,
  targetType,
  size = 32,
  dimmed = false,
  badge,
}: {
  kind: string
  targetType?: string | null
  size?: KindTileProps['size']
  dimmed?: boolean
  badge?: string
}) {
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
