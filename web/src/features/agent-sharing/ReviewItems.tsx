import { ButtonInline, Popover, TextInput } from '@keboola/design'
import { ExternalLink, Plug, Search } from '@keboola/design/icons'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { KindTile, type KindTileProps } from '../../patterns'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { SharePreviewItem } from '../admin-agents/types'
import { itemMeta, type TablesMeta } from './reviewModel'

type ItemKind = KindTileProps['kind']

const KIND_FOR_TYPE: Record<Exclude<SharePreviewItem['type'], 'connection'>, ItemKind> = {
  data_package: 'data',
  table: 'data',
  collection: 'library',
  memory_domain: 'memory',
  skill: 'skill',
}

const FILTER_OVER = 20

function Mark({ item }: { item: SharePreviewItem }) {
  if (item.type === 'connection') {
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

function breakable(name: string): ReactNode {
  const parts = name.split('_')
  return parts.map((part, i) => (
    <Fragment key={i}>
      {part}
      {i < parts.length - 1 && (
        <>
          _<wbr />
        </>
      )}
    </Fragment>
  ))
}

const isTouch = (): boolean =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(hover: none)').matches

function TableList({ names }: { names: string[] }) {
  const [term, setTerm] = useState('')
  const needle = term.trim().toLowerCase()
  const shown = needle ? names.filter((n) => n.toLowerCase().includes(needle)) : names
  return (
    <div className="rd-tbl-box">
      {names.length > FILTER_OVER && (
        <TextInput
          prefix={<Search aria-hidden />}
          value={term}
          onValueChange={setTerm}
          placeholder="Filter tables"
          aria-label="Filter tables"
        />
      )}
      <ul className="rd-tbl-list" data-testid="tables-list">
        {shown.map((n) => (
          <li key={n}>{breakable(n)}</li>
        ))}
      </ul>
      {shown.length === 0 && <div className="rd-tbl-none">No table matches.</div>}
    </div>
  )
}

function TablesButton({
  tables,
  expanded,
  onToggle,
}: {
  tables: TablesMeta
  expanded: boolean
  onToggle: () => void
}) {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const timer = useRef<number | undefined>(undefined)
  const viaClick = useRef(false)
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const show = () => {
    window.clearTimeout(timer.current)
    setOpen(true)
  }
  const hide = () => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setOpen(false), 150)
  }
  if (isTouch())
    return (
      <ButtonInline
        type="button"
        variant="custom"
        color="custom"
        className="rd-tbl"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        {tables.label}
      </ButtonInline>
    )

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <ButtonInline
          ref={triggerRef}
          type="button"
          variant="custom"
          color="custom"
          className="rd-tbl"
          aria-haspopup="dialog"
          aria-expanded={open}
          onPointerEnter={show}
          onPointerLeave={hide}
          onFocus={() => {
            viaClick.current = false
            show()
          }}
          onBlur={hide}
          onClick={(e) => {
            e.preventDefault()
            viaClick.current = true
            show()
          }}
        >
          {tables.label}
        </ButtonInline>
      </Popover.Trigger>
      <Popover.Content
        align="start"
        className="rd-tbl-pop"
        container={triggerRef.current?.closest<HTMLElement>('[role="dialog"]') ?? undefined}
        onOpenAutoFocus={(e) => {
          if (!viaClick.current) e.preventDefault()
        }}
        onPointerEnter={show}
        onPointerLeave={hide}
        onFocus={show}
        onBlur={hide}
      >
        <TableList names={tables.names} />
      </Popover.Content>
    </Popover>
  )
}

export function ItemRow({ item, owner }: { item: SharePreviewItem; owner: string }) {
  const meta = itemMeta(item, owner)
  const [expanded, setExpanded] = useState(false)
  const pieces: ReactNode[] = [
    ...meta.risks.map((r) => (
      <em key={r.text} data-risk={r.change ? 'change' : undefined}>
        {r.text}
      </em>
    )),
  ]
  if (meta.tables) {
    pieces.push(
      <Fragment key="tables">
        {meta.tables.expandable ? (
          <TablesButton
            tables={meta.tables}
            expanded={expanded}
            onToggle={() => setExpanded((v) => !v)}
          />
        ) : (
          meta.tables.label
        )}
        {` · ${meta.tables.sample}`}
      </Fragment>,
    )
  }
  if (meta.text) pieces.push(<Fragment key="text">{meta.text}</Fragment>)
  return (
    <li className="rd-row" data-testid="share-item">
      <Mark item={item} />
      <div className="tw:min-w-0">
        <div className="rd-nm">
          {item.href ? (
            <a href={item.href} className="rd-nm__link" target="_blank" rel="noopener noreferrer">
              {breakable(item.name)}
              <ExternalLink className="rd-nm__ext" aria-hidden />
            </a>
          ) : (
            breakable(item.name)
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
        {expanded && meta.tables && isTouch() && <TableList names={meta.tables.names} />}
      </div>
    </li>
  )
}
