import { Plug } from '@keboola/design/icons'
import { Fragment } from 'react'
import { KindTile, type KindTileProps } from '../../patterns'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { SharePreviewItem } from '../admin-agents/types'
import { TYPE_WORD, itemMeta } from './reviewModel'

type ItemKind = KindTileProps['kind']

/** The kind mark behind each item type; connections carry their own logo instead. */
const KIND_FOR_TYPE: Record<Exclude<SharePreviewItem['type'], 'connection'>, ItemKind> = {
  data_package: 'data',
  table: 'data',
  collection: 'library',
  memory_domain: 'memory',
  skill: 'skill',
}

function Mark({ item }: { item: SharePreviewItem }) {
  if (item.type === 'connection') {
    // A logo only when the catalog has one; otherwise a neutral tile, not a guessed monogram.
    if (item.catalog_slug && item.has_icon)
      return <McpIcon slug={item.catalog_slug} name={item.name} size={28} hasIcon />
    return (
      <KindTile kind="group" size={28}>
        <Plug aria-hidden />
      </KindTile>
    )
  }
  return <KindTile kind={KIND_FOR_TYPE[item.type]} size={28} />
}

/** One thing the agent reaches: its mark, its name, a meta line (a risk word in the danger
    colour first), and its type as a quiet word on the right. */
export function ItemRow({ item, owner }: { item: SharePreviewItem; owner: string }) {
  const meta = itemMeta(item, owner)
  const pieces = [
    ...meta.risks.map((r) => <em key={r}>{r}</em>),
    ...(meta.text ? [<Fragment key="text">{meta.text}</Fragment>] : []),
  ]
  return (
    <li className="rd-row" data-testid="share-item">
      <Mark item={item} />
      <div className="tw:min-w-0">
        <div className="rd-nm">
          {item.href ? (
            <a href={item.href} className="rd-nm__link">
              {item.name}
            </a>
          ) : (
            item.name
          )}
        </div>
        {pieces.length > 0 && (
          <div className="rd-mt">
            {pieces.map((p, i) => (
              <Fragment key={i}>
                {i > 0 && ' · '}
                {p}
              </Fragment>
            ))}
          </div>
        )}
      </div>
      <span className="rd-ty">{TYPE_WORD[item.type]}</span>
    </li>
  )
}
