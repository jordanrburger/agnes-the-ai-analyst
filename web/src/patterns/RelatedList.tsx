import { useState, type MouseEvent } from 'react'
import type { KindGlyphName } from './KindGlyph'
import { KindTile, type KindTileProps } from './KindTile'
import { ResourceChip, type ResourceKind } from './ResourceChip'

export interface RelatedItem {
  href: string
  label: string
  kind: KindTileProps['kind']
  meta?: string
}

const CHIP_KIND: Partial<Record<KindGlyphName, ResourceKind>> = {
  data: 'data',
  table: 'table',
  collection: 'collection',
  library: 'collection',
  doc: 'collection',
  skill: 'skill',
  plugins: 'plugin',
  connection: 'connection',
  memory: 'memory',
  metric: 'metric',
  app: 'app',
  agent: 'agent',
  recipe: 'recipe',
}

export interface RelatedListProps {
  label: string
  items: RelatedItem[]
  variant?: 'rows' | 'chips' | 'inline'
  lead?: string
  limit?: number
  onSelect?: (item: RelatedItem) => void
}

export function RelatedList({
  label,
  items,
  variant = 'rows',
  limit = 6,
  lead,
  onSelect,
}: RelatedListProps) {
  const [showAll, setShowAll] = useState(false)
  const select = (item: RelatedItem) =>
    onSelect
      ? (event: MouseEvent<HTMLAnchorElement>) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
          event.preventDefault()
          onSelect(item)
        }
      : undefined
  if (variant === 'inline') {
    const hidden = showAll ? 0 : Math.max(items.length - limit, 0)
    const shown = showAll ? items : items.slice(0, limit)
    return (
      <p className="related-inline" aria-label={label}>
        {lead && <>{lead} </>}
        {shown.map((item, i) => (
          <span key={item.href}>
            {i > 0 && (i === shown.length - 1 && hidden === 0 ? ' and ' : ', ')}
            <a href={item.href} onClick={select(item)}>
              {item.label}
            </a>
          </span>
        ))}
        {hidden > 0 && (
          <>
            {' and '}
            <button
              type="button"
              className="related-inline__more"
              aria-expanded={showAll}
              onClick={() => setShowAll(true)}
            >
              {hidden} more
            </button>
          </>
        )}
      </p>
    )
  }
  if (variant === 'chips') {
    const hidden = Math.max(items.length - limit, 0)
    const shown = showAll ? items : items.slice(0, limit)
    return (
      <ul className="related-chips" aria-label={label}>
        {shown.map((item) => (
          <li key={item.href}>
            <ResourceChip
              kind={CHIP_KIND[item.kind] ?? 'data'}
              glyph={CHIP_KIND[item.kind] ? undefined : item.kind}
              name={item.label}
              href={item.href}
              title={item.meta ? `${item.label} · ${item.meta}` : item.label}
              onClick={select(item)}
            />
          </li>
        ))}
        {hidden > 0 && (
          <li>
            <ResourceChip.More
              count={hidden}
              expanded={showAll}
              onClick={() => setShowAll(!showAll)}
            />
          </li>
        )}
      </ul>
    )
  }
  return (
    <ul className="related-list" aria-label={label}>
      {items.map((item) => (
        <li key={item.href}>
          <a className="related-list__row" href={item.href} onClick={select(item)}>
            <KindTile kind={item.kind} size={28} />
            <span className="related-list__text">
              <span className="related-list__name">{item.label}</span>
              {item.meta && ' '}
              {item.meta && <span className="related-list__meta">{item.meta}</span>}
            </span>
          </a>
        </li>
      ))}
    </ul>
  )
}
