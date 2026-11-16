import type { ReactNode } from 'react'
import { GlassIcon } from './GlassIcon'
import { KindGlyph, type KindGlyphProps } from './KindGlyph'

export interface KindTileProps {
  /** A resource kind (coloured by its `--ds-kind-*` token) or `group` (neutral: an audience, not content). */
  kind: KindGlyphProps['kind']
  /** 44 or 40 leads a header, 32 leads a row, 28 a compact row, 24 a dense row, 20 sits inside a chip. */
  size?: 18 | 20 | 24 | 28 | 32 | 40 | 44
  /** A different mark inside the same neutral tile (a globe for "everyone"). */
  children?: ReactNode
  tone?: string
  dimmed?: boolean
  badge?: string
}

const RADIUS = { 18: 5, 20: 6, 24: 7, 28: 8, 32: 9, 40: 10, 44: 11 } as const

const TONE: Partial<Record<KindTileProps['kind'], string>> = {
  table: 'data',
  app: 'app',
  plugins: 'plugin',
  doc: 'file',
  folder: 'file',
  agent_template: 'agent',
}

const TINTED = new Set([
  'agent',
  'app',
  'collection',
  'connection',
  'data',
  'file',
  'library',
  'memory',
  'metric',
  'page',
  'plugin',
  'recipe',
  'skill',
  'table',
])

/** A kind's glyph on its soft tint — the way a resource row announces what it is.
    Decorative: the row's own text carries the meaning. */
export function KindTile({
  kind,
  size = 32,
  children,
  tone: toneProp,
  dimmed = false,
  badge,
}: KindTileProps) {
  const tone = toneProp ?? TONE[kind] ?? kind
  const group = kind === 'group' || tone === 'neutral' || (!toneProp && !TINTED.has(tone))
  return (
    <GlassIcon
      dataKindTile={kind}
      size={size}
      radius={RADIUS[size]}
      glass={false}
      colour={`var(--ds-kind-${tone})`}
      soft={group ? 'var(--ds-surface-sunken)' : `var(--ds-kind-${tone}-soft)`}
      ink={
        group ? 'var(--ds-text-secondary)' : `var(--ds-kind-${tone}-mark, var(--ds-kind-${tone}))`
      }
      dimmed={dimmed}
    >
      <span
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: '58%',
          height: '58%',
          lineHeight: 0,
        }}
      >
        {children ?? <KindGlyph kind={kind} size={Math.round(size * 0.58)} />}
      </span>
      {badge ? (
        <span className="kind-tile__badge" data-tile-badge>
          {badge}
        </span>
      ) : null}
    </GlassIcon>
  )
}
