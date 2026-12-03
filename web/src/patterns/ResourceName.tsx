import { Button } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import type { AnchorHTMLAttributes, CSSProperties, ReactNode } from 'react'
import type { KindGlyphName } from './KindGlyph'
import { KindTile } from './KindTile'

export interface ResourceNameProps {
  /** The mark before the name. Omit it for a list that draws no tile. */
  kind?: KindGlyphName
  tone?: string
  mark?: ReactNode
  title: string
  href?: string
  meta?: ReactNode
  badge?: ReactNode
  /** Small marks after the title that shrink and clip before the title does
      (a title stays whole, its flags give way). `badge` is the one that
      keeps its size while the title ellipsizes. */
  flags?: ReactNode
  /** Chips on the second line, ahead of `meta`. */
  lead?: ReactNode
  /** Extra attributes for the title link: click handler, `aria-current`,
      `title`, `data-*`. */
  linkProps?: Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href' | 'className'> & {
    [data: `data-${string}`]: string | undefined
  }
  /** Lines a title may wrap to before it is cut (card 2, row 1 by default). */
  titleLines?: number
  /** Lines the second line may wrap to before it is cut (row 1, card 2 by default). */
  metaLines?: number
  /** Vertical margin around the card's actions, in px. The default -4 pulls
      32px icon buttons into the title's line height; 0 lets them set it. */
  actionsMargin?: number
  /** Card variant: trailing icon actions at the end of the title line. */
  actions?: ReactNode
  detail?: ReactNode
  subtitle?: ReactNode
  pinDetail?: boolean
  expand?: {
    open: boolean
    onToggle: () => void
    label: string
  }
  alignWithExpand?: boolean
  nested?: boolean
  variant?: 'row' | 'card'
}

export function ResourceName({
  kind,
  tone,
  mark,
  title,
  href,
  meta,
  badge,
  flags,
  lead,
  linkProps,
  titleLines,
  metaLines,
  actionsMargin,
  actions,
  detail,
  subtitle,
  pinDetail = false,
  expand,
  alignWithExpand = false,
  nested = false,
  variant = 'row',
}: ResourceNameProps) {
  const card = variant === 'card'
  const titleNode = href ? (
    <a
      title={title}
      {...linkProps}
      href={href}
      className="resource-name__title"
      data-card-title=""
      draggable={false}
    >
      {title}
    </a>
  ) : (
    <span className="resource-name__title" title={title} data-card-title="">
      {title}
    </span>
  )
  return (
    <div
      className={[
        'resource-name',
        card && 'resource-name--card',
        nested && 'resource-name--nested',
        flags && 'resource-name--flags',
        !card && titleLines && 'resource-name--title-lines',
        !card && metaLines && 'resource-name--meta-lines',
        card && pinDetail && 'resource-name--pin-detail',
      ]
        .filter(Boolean)
        .join(' ')}
      style={
        {
          ...(titleLines ? { '--resource-name-title-lines': titleLines } : null),
          ...(actionsMargin !== undefined
            ? { '--resource-name-actions-margin': `${actionsMargin}px` }
            : null),
          ...(metaLines ? { '--resource-name-meta-lines': metaLines } : null),
        } as CSSProperties
      }
    >
      {!card &&
        (expand ? (
          <Button
            type="button"
            variant="invisible"
            size="icon-xs"
            aria-expanded={expand.open}
            aria-label={expand.label}
            onClick={expand.onToggle}
            className="resource-name__expand"
            data-open={expand.open ? '' : undefined}
          >
            <ChevronRight aria-hidden size={14} />
          </Button>
        ) : (
          alignWithExpand && <span aria-hidden className="resource-name__expand-slot" />
        ))}
      {mark ?? (kind && <KindTile kind={kind} tone={tone} size={card ? 32 : nested ? 24 : 32} />)}
      <span className="resource-name__text">
        <span className="resource-name__line">
          {titleNode}
          {badge}
          {flags && (
            <span className="resource-name__flags">
              <span aria-hidden className="resource-name__flags-strut" />
              {flags}
            </span>
          )}
          {card && actions && <span className="resource-name__actions">{actions}</span>}
        </span>
        {card && subtitle && <span className="resource-name__subtitle">{subtitle}</span>}
        {(lead || meta || (card && pinDetail)) && (
          <span className="resource-name__second">
            {lead && <span className="resource-name__lead">{lead}</span>}
            {(meta || (card && pinDetail)) && <span className="resource-name__meta">{meta}</span>}
          </span>
        )}
        {detail && <span className="resource-name__detail">{detail}</span>}
      </span>
    </div>
  )
}
