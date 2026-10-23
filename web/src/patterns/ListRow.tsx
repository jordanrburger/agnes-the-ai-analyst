import type { ButtonHTMLAttributes, CSSProperties, MouseEvent, ReactNode, Ref } from 'react'
import { AppLink } from './AppLink'

type Tone = 'danger'
type NoteTone = 'danger' | 'warning'

interface ListRowBase {
  title: ReactNode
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
  size?: 'large'
}

export interface ListRowButtonProps
  extends
    ListRowBase,
    Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'title' | 'children' | 'type' | 'className'> {
  href?: undefined
  interactive?: boolean
  ref?: Ref<HTMLButtonElement>
}

export interface ListRowLinkProps extends ListRowBase {
  href: string
  newTab?: boolean
  'aria-label'?: string
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void
  ref?: Ref<HTMLAnchorElement>
  [data: `data-${string}`]: string | undefined
}

export type ListRowProps = ListRowButtonProps | ListRowLinkProps

function Body({
  title,
  mark,
  sub,
  note,
  noteMark,
  noteTone,
  meta,
  trailing,
  clamp = 2,
}: ListRowBase) {
  const hasEnd = meta != null || trailing != null
  return (
    <>
      {mark != null && <span className="list-row__mark">{mark}</span>}
      <span className="list-row__text" style={{ '--list-row-clamp': clamp } as CSSProperties}>
        <span className="list-row__title">{title}</span>
        {sub != null && <span className="list-row__sub">{sub}</span>}
        {note != null && (
          <span className="list-row__note" data-tone={noteTone}>
            {noteMark}
            <span className="list-row__note-text">{note}</span>
          </span>
        )}
      </span>
      {hasEnd && (
        <span className="list-row__end">
          {meta != null && <span className="list-row__meta">{meta}</span>}
          {trailing}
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
  presentational,
  inert,
  children,
}: Pick<
  ListRowBase,
  'muted' | 'strong' | 'tone' | 'selected' | 'action' | 'actionReveal' | 'size'
> & {
  presentational?: boolean
  inert?: boolean
  children: ReactNode
}) {
  return (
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
    >
      {children}
      {action != null && <span className="list-row__action">{action}</span>}
    </div>
  )
}

const dataAttributes = (props: object) =>
  Object.fromEntries(Object.entries(props).filter(([key]) => key.startsWith('data-')))

function LinkRow({
  href,
  newTab,
  selected,
  tooltip,
  'aria-label': label,
  onClick,
  ref,
  ...row
}: ListRowLinkProps) {
  return (
    <Shell {...row} selected={selected}>
      <AppLink
        {...dataAttributes(row)}
        ref={ref}
        href={href}
        target={newTab ? '_blank' : undefined}
        rel={newTab ? 'noopener noreferrer' : undefined}
        className="list-row__main"
        aria-current={selected ? 'page' : undefined}
        aria-label={label}
        title={tooltip}
        onClick={onClick}
      >
        <Body {...row} />
      </AppLink>
    </Shell>
  )
}

function ButtonRow({
  title,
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
  interactive = true,
  role,
  ...rest
}: ListRowButtonProps) {
  const state =
    role === 'option' ? { 'aria-selected': selected ?? false } : { 'aria-pressed': selected }
  const body = (
    <Body
      title={title}
      mark={mark}
      sub={sub}
      note={note}
      noteMark={noteMark}
      noteTone={noteTone}
      meta={meta}
      trailing={trailing}
      clamp={clamp}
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
