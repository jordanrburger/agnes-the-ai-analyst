import { Card } from '@keboola/design'
import {
  useId,
  type ButtonHTMLAttributes,
  type CSSProperties,
  type MouseEvent,
  type ReactNode,
  type Ref,
} from 'react'
import { AppLink } from './AppLink'
import { useBranchTreeRow, type BranchTreeRow } from './BranchList'

type Tone = 'danger'
type NoteTone = 'danger' | 'warning'

interface ListRowBase {
  title: ReactNode
  byline?: ReactNode
  mark?: ReactNode
  sub?: ReactNode
  note?: ReactNode
  noteMark?: ReactNode
  noteTone?: NoteTone
  meta?: ReactNode
  trailing?: ReactNode
  action?: ReactNode
  actionReveal?: 'hover'
  clamp?: number
  muted?: boolean
  strong?: boolean
  tone?: Tone
  selected?: boolean
  expanded?: boolean
  tooltip?: string
  size?: 'large' | 'hero'
  unread?: boolean
  card?: boolean
  onContextMenu?: (event: MouseEvent<HTMLDivElement>) => void
}

export interface ListRowButtonProps
  extends
    ListRowBase,
    Omit<
      ButtonHTMLAttributes<HTMLButtonElement>,
      'title' | 'children' | 'type' | 'className' | 'onContextMenu'
    > {
  href?: undefined
  interactive?: boolean
  ref?: Ref<HTMLButtonElement>
}

export interface ListRowLinkProps extends ListRowBase {
  href: string
  newTab?: boolean
  'aria-label'?: string
  tabIndex?: number
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void
  ref?: Ref<HTMLAnchorElement>
  [data: `data-${string}`]: string | undefined
}

export type ListRowProps = ListRowButtonProps | ListRowLinkProps

function Body({
  title,
  byline,
  mark,
  sub,
  note,
  noteMark,
  noteTone,
  meta,
  trailing,
  unread,
  clamp = 2,
  ids,
}: ListRowBase & { ids?: RowIds }) {
  const hasEnd = meta != null || trailing != null || unread === true
  return (
    <>
      {mark != null && <span className="list-row__mark">{mark}</span>}
      <span className="list-row__text" style={{ '--list-row-clamp': clamp } as CSSProperties}>
        {byline != null && <span className="list-row__byline">{byline}</span>}
        <span className="list-row__title" id={ids?.title}>
          {title}
        </span>
        {sub != null && (
          <span className="list-row__sub" id={ids?.sub}>
            {sub}
          </span>
        )}
        {note != null && (
          <span className="list-row__note" data-tone={noteTone} id={ids?.note}>
            {noteMark}
            <span className="list-row__note-text">{note}</span>
          </span>
        )}
      </span>
      {hasEnd && (
        <span className="list-row__end">
          {meta != null && <span className="list-row__meta">{meta}</span>}
          {trailing}
          {unread && <span className="list-row__unread" role="img" aria-label="Unread" />}
        </span>
      )}
    </>
  )
}

function Shell({
  muted,
  strong,
  tone,
  selected,
  action,
  actionReveal,
  size,
  unread,
  card,
  onContextMenu,
  presentational,
  inert,
  children,
}: Pick<
  ListRowBase,
  | 'muted'
  | 'strong'
  | 'tone'
  | 'selected'
  | 'action'
  | 'actionReveal'
  | 'size'
  | 'unread'
  | 'card'
  | 'onContextMenu'
> & {
  presentational?: boolean
  inert?: boolean
  children: ReactNode
}) {
  const row = (
    <div
      className="list-row"
      role={presentational ? 'presentation' : undefined}
      data-muted={muted || undefined}
      data-strong={strong || undefined}
      data-tone={tone}
      data-selected={selected || undefined}
      data-action={action != null || undefined}
      data-action-reveal={(action != null && actionReveal) || undefined}
      data-inert={inert || undefined}
      data-size={size}
      data-unread={unread || undefined}
      data-card={card || undefined}
      onContextMenu={onContextMenu}
    >
      {children}
      {action != null && <span className="list-row__action">{action}</span>}
    </div>
  )
  return card ? (
    <Card bordered padding="none">
      {row}
    </Card>
  ) : (
    row
  )
}

interface RowIds {
  title: string
  sub: string
  note: string
}

function useRowIds(tree: BranchTreeRow | null): RowIds | undefined {
  const base = useId()
  return tree ? { title: `${base}-title`, sub: `${base}-sub`, note: `${base}-note` } : undefined
}

function treeAttributes(
  row: BranchTreeRow | null,
  ids?: RowIds,
  parts?: { sub?: unknown; note?: unknown },
) {
  if (!row) return {}
  const described = [parts?.sub != null ? ids?.sub : null, parts?.note != null ? ids?.note : null]
    .filter(Boolean)
    .join(' ')
  return {
    role: 'treeitem',
    'aria-labelledby': ids?.title,
    'aria-describedby': described || undefined,
    tabIndex: row.tabIndex,
    'aria-level': row.level,
    'aria-setsize': row.setSize,
    'aria-posinset': row.posInSet,
    'aria-expanded': row.expanded,
    'aria-owns': row.expanded ? row.groupId : undefined,
  }
}

const dataAttributes = (props: object) =>
  Object.fromEntries(Object.entries(props).filter(([key]) => key.startsWith('data-')))

function LinkRow({
  href,
  newTab,
  selected,
  tooltip,
  'aria-label': label,
  tabIndex,
  onClick,
  ref,
  ...row
}: ListRowLinkProps) {
  const tree = useBranchTreeRow()
  const ids = useRowIds(tree)
  return (
    <Shell {...row} selected={selected}>
      <AppLink
        {...dataAttributes(row)}
        ref={ref}
        href={href}
        external={newTab}
        externalMark={false}
        className="list-row__main"
        aria-current={selected ? 'page' : undefined}
        aria-label={label}
        tabIndex={tabIndex}
        title={tooltip}
        onClick={onClick}
        {...treeAttributes(tree, ids, row)}
      >
        <Body {...row} ids={ids} />
      </AppLink>
    </Shell>
  )
}

function ButtonRow({
  title,
  byline,
  mark,
  sub,
  note,
  noteMark,
  noteTone,
  meta,
  trailing,
  action,
  actionReveal,
  clamp,
  muted,
  strong,
  tone,
  selected,
  expanded,
  tooltip,
  size,
  unread,
  card,
  onContextMenu,
  interactive = true,
  role,
  ...rest
}: ListRowButtonProps) {
  const tree = useBranchTreeRow()
  const ids = useRowIds(tree)
  const state = tree
    ? treeAttributes(tree, ids, { sub, note })
    : role === 'option'
      ? { 'aria-selected': selected ?? false }
      : { 'aria-pressed': selected }
  const body = (
    <Body
      title={title}
      byline={byline}
      mark={mark}
      sub={sub}
      note={note}
      noteMark={noteMark}
      noteTone={noteTone}
      meta={meta}
      trailing={trailing}
      unread={unread}
      clamp={clamp}
      ids={ids}
    />
  )
  return (
    <Shell
      muted={muted}
      strong={strong}
      tone={tone}
      selected={selected}
      action={action}
      actionReveal={actionReveal}
      size={size}
      unread={unread}
      card={card}
      onContextMenu={onContextMenu}
      inert={!interactive}
      presentational={interactive}
    >
      {interactive ? (
        <button
          type="button"
          className="list-row__main"
          role={role}
          title={tooltip}
          aria-expanded={expanded}
          {...state}
          {...rest}
        >
          {body}
        </button>
      ) : (
        <div className="list-row__main" title={tooltip}>
          {body}
        </div>
      )}
    </Shell>
  )
}

export function ListRow(props: ListRowProps) {
  return props.href === undefined ? <ButtonRow {...props} /> : <LinkRow {...props} />
}
