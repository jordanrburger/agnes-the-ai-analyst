import { Badge, Button, Checkbox, Progress } from '@keboola/design'
import { ArrowDown, ArrowUp, Check, ChevronDown, TriangleAlert } from '@keboola/design/icons'
import { useId, useState, type MouseEvent, type ReactNode } from 'react'
import { pluralize } from './pluralize'
import './ChatBlocks.css'

export function ChatCaption({
  icon: givenIcon,
  title,
  meta,
  actions,
  tone,
}: {
  icon?: ReactNode
  title?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  tone?: 'warn'
}) {
  const icon = tone === 'warn' ? <TriangleAlert /> : givenIcon
  return (
    <header className="chat-caption" data-tone={tone}>
      {icon && (
        <span className="chat-caption__icon" aria-hidden>
          {icon}
        </span>
      )}
      <span className="chat-caption__text">
        {title && <span className="chat-caption__title">{title}</span>}
        {meta && <span className="chat-caption__meta">{meta}</span>}
      </span>
      {actions && <span className="chat-caption__actions">{actions}</span>}
    </header>
  )
}

export function ChatKeyNumber({
  label,
  value,
  unit,
  caption,
}: {
  label: string
  value: ReactNode
  unit?: ReactNode
  caption: ReactNode
}) {
  return (
    <section className="chat-key" aria-label={label}>
      {caption}
      <span className="chat-key__value">
        {value}
        {unit && <span className="chat-key__unit">{unit}</span>}
      </span>
    </section>
  )
}

export function ChatFigure({
  label,
  caption,
  toolbar,
  children,
}: {
  label: string
  caption: ReactNode
  toolbar?: ReactNode
  children: ReactNode
}) {
  return (
    <figure className="chat-figure" aria-label={label}>
      {caption}
      {toolbar && <div className="chat-view-frame__toolbar">{toolbar}</div>}
      <div className="chat-figure__body">{children}</div>
    </figure>
  )
}

export type ChatThingTone = 'doc' | 'pdf' | 'slides' | 'sheet' | 'app'

export interface ChatThingItem {
  key: string
  kind: ReactNode
  tone?: ChatThingTone
  name: ReactNode
  hint?: ReactNode
  meta?: ReactNode
  snippet?: ReactNode
  snippetEnd?: ReactNode
  actions?: ReactNode
  hoverActions?: ReactNode
  select?: { checked: boolean; onChange: (checked: boolean) => void; label: string }
  onOpen?: () => void
  current?: boolean
}

const OWN_CLICK = 'a, button, input, label, [role="checkbox"]'

const rowClick = (item: ChatThingItem) => {
  if (item.select) return () => item.select?.onChange(!item.select.checked)
  const open = item.onOpen
  if (!open) return undefined
  return (event: MouseEvent<HTMLLIElement>) => {
    if (event.target instanceof Element && event.target.closest(OWN_CLICK)) return
    if (window.getSelection()?.toString()) return
    open()
  }
}

export function ChatThingList({
  label,
  caption,
  items,
  footer,
  tone,
  status,
  variant,
}: {
  label: string
  caption: ReactNode
  items: readonly ChatThingItem[]
  footer?: ReactNode
  tone?: 'warn'
  status?: ReactNode
  variant?: 'documents'
}) {
  return (
    <section className="chat-things" aria-label={label} data-tone={tone} data-variant={variant}>
      {caption}
      {status && <div className="chat-things__status">{status}</div>}
      {items.length > 0 && (
        <ul className="chat-things__list">
          {items.map((item) => (
            <li
              key={item.key}
              className="chat-things__row"
              data-selected={item.select?.checked || undefined}
              data-selectable={item.select ? true : undefined}
              data-openable={!item.select && item.onOpen ? true : undefined}
              data-current={item.current || undefined}
              aria-current={item.current || undefined}
              tabIndex={!item.select && item.onOpen ? -1 : undefined}
              onClick={rowClick(item)}
            >
              {item.select ? (
                <span className="chat-things__pick" onClick={(event) => event.stopPropagation()}>
                  <Checkbox
                    checked={item.select.checked}
                    aria-label={item.select.label}
                    onCheckedChange={(checked) => item.select?.onChange(checked === true)}
                  />
                </span>
              ) : (
                <span className="chat-things__kind" data-tone={item.tone} aria-hidden>
                  {item.kind}
                </span>
              )}
              <span className="chat-things__body">
                <span className="chat-things__name">
                  {item.name}
                  {item.hint && <span className="chat-things__hint">{item.hint}</span>}
                </span>
                {item.meta && <span className="chat-things__meta">{item.meta}</span>}
                {item.snippet &&
                  (item.snippetEnd ? (
                    <span className="chat-things__quote">
                      <span className="chat-things__snippet">{item.snippet}</span>
                      <span className="chat-things__snippet-end">{item.snippetEnd}</span>
                    </span>
                  ) : (
                    <span className="chat-things__snippet">{item.snippet}</span>
                  ))}
              </span>
              {(item.actions || item.hoverActions) && (
                <span className="chat-things__actions">
                  {item.hoverActions && (
                    <span className="chat-things__hover">{item.hoverActions}</span>
                  )}
                  {item.actions}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {footer && <div className="chat-things__more">{footer}</div>}
    </section>
  )
}

export function ChatView({
  label,
  title,
  note,
  children,
}: {
  label: string
  title?: ReactNode
  note?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="chat-view" aria-label={label}>
      {title && (
        <div className="chat-view__title" role="heading" aria-level={3}>
          {title}
        </div>
      )}
      {children}
      {note && <p className="chat-view__note">{note}</p>}
    </section>
  )
}

export function ChatViewBar({ children, end }: { children?: ReactNode; end?: ReactNode }) {
  return (
    <div className="chat-view__bar">
      {children}
      {end && <span className="chat-view__bar-end">{end}</span>}
    </div>
  )
}

export function ChatViewControl({ label, children }: { label?: ReactNode; children: ReactNode }) {
  return (
    <span className="chat-view__control">
      {label && (
        <span className="chat-view__control-label" aria-hidden>
          {label}
        </span>
      )}
      {children}
    </span>
  )
}

export function ChatViewFrame({
  label,
  caption,
  toolbar,
  footer,
  children,
}: {
  label: string
  caption?: ReactNode
  toolbar?: ReactNode
  footer?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="chat-view-frame" aria-label={label}>
      {caption}
      {toolbar && <div className="chat-view-frame__toolbar">{toolbar}</div>}
      <div className="chat-view-frame__body">{children}</div>
      {footer && <div className="chat-view-frame__footer">{footer}</div>}
    </section>
  )
}

export function ChatViewNote({ children }: { children: ReactNode }) {
  return <p className="chat-view-note">{children}</p>
}

export function ChatViewEmpty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <p className="chat-view-empty" role="status">
      <span>{children}</span>
      {action}
    </p>
  )
}

export interface ChatMetricItem {
  key: string
  label: string
  value: ReactNode
  unit?: ReactNode
  change?: ReactNode
  note?: ReactNode
  basis?: ReactNode
}

export function ChatMetrics({
  label,
  items,
  footnote,
}: {
  label: string
  items: readonly ChatMetricItem[]
  footnote?: ReactNode
}) {
  const grid = (
    <dl className="chat-metrics" aria-label={label} data-count={Math.min(items.length, 4)}>
      {items.map((item) => (
        <div key={item.key} className="chat-metrics__cell">
          <dt className="chat-metrics__label" title={item.label}>
            {item.label}
          </dt>
          <dd className="chat-metrics__value">
            {item.value}
            {item.unit && <span className="chat-metrics__unit">{item.unit}</span>}
          </dd>
          {(item.change || item.basis) && (
            <dd className="chat-metrics__change">
              {item.change}
              {item.basis && <span className="chat-metrics__tag">{item.basis}</span>}
            </dd>
          )}
          {item.note && <dd className="chat-metrics__note">{item.note}</dd>}
        </div>
      ))}
    </dl>
  )
  return footnote ? (
    <div className="chat-metrics-wrap">
      {grid}
      <p className="chat-metrics__footnote">{footnote}</p>
    </div>
  ) : (
    grid
  )
}

export interface ChatChecklistItem {
  id: string
  label: ReactNode
  detail?: ReactNode
  meta?: ReactNode
  done: boolean
}

export function ChatChecklist({
  label,
  caption,
  items,
  onToggle,
  footer,
}: {
  label: string
  caption?: ReactNode
  items: readonly ChatChecklistItem[]
  onToggle: (id: string, done: boolean) => void
  footer?: ReactNode
}) {
  const base = useId()
  return (
    <section className="chat-view-frame chat-checklist" aria-label={label}>
      {caption}
      <ul className="chat-checklist__list">
        {items.map((item) => {
          const inputId = `${base}-${item.id}`
          return (
            <li key={item.id} className="chat-checklist__row" data-done={item.done || undefined}>
              <Checkbox
                id={inputId}
                aria-labelledby={`${inputId}-label`}
                checked={item.done}
                onCheckedChange={(on) => onToggle(item.id, on === true)}
              />
              <span className="chat-checklist__body">
                <label id={`${inputId}-label`} htmlFor={inputId} className="chat-checklist__label">
                  {item.label}
                </label>
                {item.detail && <span className="chat-checklist__detail">{item.detail}</span>}
              </span>
              {item.meta && <span className="chat-checklist__meta">{item.meta}</span>}
            </li>
          )
        })}
      </ul>
      {footer && <p className="chat-checklist__foot">{footer}</p>}
    </section>
  )
}

export type ChatTimelineState = 'done' | 'current' | 'upcoming' | 'failed' | 'skipped'

export interface ChatTimelineItem {
  key: string
  when: ReactNode
  title: ReactNode
  detail?: ReactNode
  state: ChatTimelineState
  stateText?: string
}

function TimelineRow({ item }: { item: ChatTimelineItem }) {
  const [open, setOpen] = useState(item.state === 'failed')
  const detailId = useId()
  return (
    <li className="chat-timeline__item" data-state={item.state}>
      <span className="chat-timeline__dot" aria-hidden>
        {item.state === 'done' && <Check />}
      </span>
      <span className="chat-timeline__when">{item.when}</span>
      <span className="chat-timeline__head">
        {item.detail ? (
          <button
            type="button"
            className="chat-timeline__title chat-timeline__title--toggle"
            aria-expanded={open}
            aria-controls={detailId}
            onClick={() => setOpen((was) => !was)}
          >
            {item.title}
            {item.stateText && <span className="tw:sr-only"> ({item.stateText})</span>}
          </button>
        ) : (
          <span className="chat-timeline__title">
            {item.title}
            {item.stateText && <span className="tw:sr-only"> ({item.stateText})</span>}
          </span>
        )}
        {item.detail && (
          <span
            className="chat-timeline__toggle"
            data-open={open || undefined}
            aria-hidden
            onClick={() => setOpen((was) => !was)}
          >
            <ChevronDown />
          </span>
        )}
      </span>
      {item.detail && (
        <span id={detailId} className="chat-timeline__detail" hidden={!open}>
          {item.detail}
        </span>
      )}
    </li>
  )
}

export function ChatTimeline({
  label,
  caption,
  items,
}: {
  label: string
  caption?: ReactNode
  items: readonly ChatTimelineItem[]
}) {
  return (
    <section className="chat-timeline" aria-label={label}>
      {caption}
      <ol className="chat-timeline__list">
        {items.map((item) => (
          <TimelineRow key={item.key} item={item} />
        ))}
      </ol>
    </section>
  )
}

export function ChatFlowSteps({
  label,
  caption,
  items,
  current,
}: {
  label: string
  caption?: ReactNode
  items: readonly { key: string; title: ReactNode; detail?: ReactNode }[]
  current?: number
}) {
  return (
    <section className="chat-flow" aria-label={label}>
      {caption}
      <ol className="chat-flow__list">
        {items.map((item, index) => (
          <li
            key={item.key}
            className="chat-flow__step"
            data-state={
              current === undefined
                ? undefined
                : index < current
                  ? 'done'
                  : index === current
                    ? 'current'
                    : 'next'
            }
            aria-current={current === index ? 'step' : undefined}
          >
            <span className="chat-flow__number" aria-hidden>
              {current !== undefined && index < current ? <Check /> : index + 1}
            </span>
            <span className="chat-flow__body">
              <span className="chat-flow__title">{item.title}</span>
              {item.detail && <span className="chat-flow__detail">{item.detail}</span>}
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

export type ChatProgressTone = 'default' | 'success' | 'warning' | 'error'

export interface ChatProgressItem {
  key: string
  label: ReactNode
  percent: number
  shown: ReactNode
  tone: ChatProgressTone
  status?: ReactNode
  note?: ReactNode
}

export function ChatProgressList({
  label,
  caption,
  items,
}: {
  label: string
  caption?: ReactNode
  items: readonly ChatProgressItem[]
}) {
  return (
    <section className="chat-view-frame chat-progress" aria-label={label}>
      {caption}
      <ul className="chat-progress__list">
        {items.map((item) => (
          <li key={item.key} className="chat-progress__row">
            <span className="chat-progress__head">
              <span className="chat-progress__label">{item.label}</span>
              {item.status && <span className="chat-progress__status">{item.status}</span>}
              <span className="chat-progress__shown">{item.shown}</span>
            </span>
            <Progress
              value={Math.max(0, Math.min(100, item.percent))}
              size="sm"
              variant={item.tone}
              aria-label={typeof item.label === 'string' ? item.label : undefined}
            />
            {item.note && <span className="chat-progress__note">{item.note}</span>}
          </li>
        ))}
      </ul>
    </section>
  )
}

export interface ChatCompareOption {
  id: string
  name: ReactNode
  plainName: string
  summary?: ReactNode
  recommended?: boolean
  values: readonly ReactNode[]
  pros: readonly ReactNode[]
  cons: readonly ReactNode[]
}

const PICKED = { Pick: 'Picked', Choose: 'Chosen' } as const

export function ChatCompare({
  label,
  caption,
  criteria,
  options,
  selected,
  onSelect,
  footer,
  pickLabel = 'Pick',
}: {
  label: string
  caption?: ReactNode
  pickLabel?: 'Pick' | 'Choose'
  criteria: readonly ReactNode[]
  options: readonly ChatCompareOption[]
  selected: string | null
  onSelect?: (id: string | null) => void
  footer?: ReactNode
}) {
  const hasPros = options.some((option) => option.pros.length > 0)
  const hasCons = options.some((option) => option.cons.length > 0)
  const hasSummary = options.some((option) => option.summary)
  const cell = (option: ChatCompareOption) =>
    `chat-compare__cell${option.id === selected ? ' chat-compare__cell--picked' : ''}`
  const points = (list: readonly ReactNode[]) =>
    list.length > 0 ? (
      <ul className="chat-compare__points">
        {list.map((point, index) => (
          <li key={index}>{point}</li>
        ))}
      </ul>
    ) : (
      <span className="chat-compare__none">None noted</span>
    )
  return (
    <section className="chat-view-frame chat-compare" aria-label={label}>
      {caption}
      <div className="chat-compare__scroll">
        <table className="chat-compare__table" data-count={options.length}>
          <thead>
            <tr>
              <td className="chat-compare__corner" />
              {options.map((option) => (
                <th
                  key={option.id}
                  scope="col"
                  className={cell(option)}
                  data-recommended={option.recommended || undefined}
                >
                  <span className="chat-compare__name">{option.name}</span>
                  {option.recommended && (
                    <Badge color="success-subtle" variant="pill">
                      Recommended
                    </Badge>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {hasSummary && (
              <tr>
                <th scope="row" className="chat-compare__label">
                  In short
                </th>
                {options.map((option) => (
                  <td key={option.id} className={cell(option)}>
                    {option.summary}
                  </td>
                ))}
              </tr>
            )}
            {criteria.map((criterion, at) => (
              <tr key={at}>
                <th scope="row" className="chat-compare__label">
                  {criterion}
                </th>
                {options.map((option) => (
                  <td key={option.id} className={cell(option)}>
                    {option.values[at] ?? <span className="chat-compare__none">Not known</span>}
                  </td>
                ))}
              </tr>
            ))}
            {hasPros && (
              <tr>
                <th scope="row" className="chat-compare__label">
                  For
                </th>
                {options.map((option) => (
                  <td key={option.id} className={cell(option)}>
                    {points(option.pros)}
                  </td>
                ))}
              </tr>
            )}
            {hasCons && (
              <tr>
                <th scope="row" className="chat-compare__label">
                  Against
                </th>
                {options.map((option) => (
                  <td key={option.id} className={cell(option)}>
                    {points(option.cons)}
                  </td>
                ))}
              </tr>
            )}
            {onSelect && (
              <tr>
                <td className="chat-compare__corner" />
                {options.map((option) => {
                  const picked = option.id === selected
                  return (
                    <td key={option.id} className={cell(option)}>
                      <Button
                        variant={picked ? 'primary' : 'secondary'}
                        size="small"
                        aria-pressed={picked}
                        aria-label={`${picked ? PICKED[pickLabel] : pickLabel} ${option.plainName}`}
                        onClick={() => onSelect(picked ? null : option.id)}
                      >
                        {picked && <Check aria-hidden />}
                        {picked ? PICKED[pickLabel] : pickLabel}
                      </Button>
                    </td>
                  )
                })}
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="chat-compare__cards" role="list">
        {options.map((option) => {
          const picked = option.id === selected
          return (
            <div
              key={option.id}
              role="listitem"
              className="chat-compare__card"
              data-picked={picked || undefined}
            >
              <span className="chat-compare__card-head">
                <span className="chat-compare__name">{option.name}</span>
                {option.recommended && (
                  <Badge color="success-subtle" variant="pill">
                    Recommended
                  </Badge>
                )}
              </span>
              {option.summary && <span className="chat-compare__summary">{option.summary}</span>}
              {criteria.length > 0 && (
                <dl className="chat-compare__facts">
                  {criteria.map((criterion, at) => (
                    <div key={at} className="chat-compare__fact">
                      <dt>{criterion}</dt>
                      <dd>
                        {option.values[at] ?? <span className="chat-compare__none">Not known</span>}
                      </dd>
                    </div>
                  ))}
                </dl>
              )}
              {option.pros.length > 0 && (
                <span className="chat-compare__card-points">
                  <span className="chat-compare__card-label">For</span>
                  {points(option.pros)}
                </span>
              )}
              {option.cons.length > 0 && (
                <span className="chat-compare__card-points">
                  <span className="chat-compare__card-label">Against</span>
                  {points(option.cons)}
                </span>
              )}
              {onSelect && (
                <span>
                  <Button
                    variant={picked ? 'primary' : 'secondary'}
                    size="small"
                    aria-pressed={picked}
                    aria-label={`${picked ? PICKED[pickLabel] : pickLabel} ${option.plainName}`}
                    onClick={() => onSelect(picked ? null : option.id)}
                  >
                    {picked && <Check aria-hidden />}
                    {picked ? PICKED[pickLabel] : pickLabel}
                  </Button>
                </span>
              )}
            </div>
          )
        })}
      </div>
      {footer && <div className="chat-view-frame__footer">{footer}</div>}
    </section>
  )
}

export interface ChatScheduleDay {
  key: string
  weekday: string
  day: string
  full: string
  count: number
  today?: boolean
}

export interface ChatScheduleEntry {
  key: string
  time?: ReactNode
  title: ReactNode
  detail?: ReactNode
  tag?: ReactNode
  tagTone?: 'warning'
}

export function ChatSchedule({
  label,
  caption,
  days,
  selected,
  onSelect,
  entries,
  empty,
}: {
  label: string
  caption?: ReactNode
  days: readonly ChatScheduleDay[]
  selected: string
  onSelect: (key: string) => void
  entries: readonly ChatScheduleEntry[]
  empty: ReactNode
}) {
  const picked = days.find((day) => day.key === selected)
  return (
    <section className="chat-view-frame chat-schedule" aria-label={label}>
      {caption}
      <div className="chat-schedule__days" role="group" aria-label="Days">
        {days.map((day) => (
          <Button
            key={day.key}
            variant="invisible"
            className="chat-schedule__day"
            aria-pressed={day.key === selected}
            aria-label={`${day.full}, ${pluralize(day.count, 'item', 'items')}${day.today ? ', today' : ''}`}
            data-today={day.today || undefined}
            onClick={() => onSelect(day.key)}
          >
            <span className="chat-schedule__weekday">{day.weekday}</span>
            <span className="chat-schedule__date">{day.day}</span>
            <span className="chat-schedule__count" aria-hidden>
              {day.count > 0 ? day.count : '–'}
            </span>
          </Button>
        ))}
      </div>
      <div className="chat-schedule__agenda" aria-live="polite">
        <div className="chat-schedule__picked">{picked?.full}</div>
        {entries.length === 0 ? (
          <p className="chat-schedule__empty">{empty}</p>
        ) : (
          <ul className="chat-schedule__list">
            {entries.map((entry) => (
              <li key={entry.key} className="chat-schedule__entry">
                <span className="chat-schedule__time">{entry.time}</span>
                <span className="chat-schedule__body">
                  <span className="chat-schedule__title">
                    {entry.title}
                    {entry.tag && (
                      <span className="chat-schedule__tag" data-tone={entry.tagTone}>
                        {entry.tag}
                      </span>
                    )}
                  </span>
                  {entry.detail && <span className="chat-schedule__detail">{entry.detail}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

export interface ChatViewColumn {
  key: string
  label: string
  numeric?: boolean
  nowrap?: boolean
}

const cellClass = (column: ChatViewColumn | undefined) =>
  [column?.numeric && 'chat-data__num', column?.nowrap && 'chat-view-table__nowrap']
    .filter(Boolean)
    .join(' ') || undefined

export interface ChatViewSort {
  key: string
  dir: 'asc' | 'desc'
}

const arrow = (dir: 'asc' | 'desc') =>
  dir === 'asc' ? <ArrowUp aria-hidden /> : <ArrowDown aria-hidden />

export function ChatViewTable({
  label,
  caption,
  toolbar,
  footer,
  columns,
  rows,
  sort,
  onSort,
  empty,
  scroll = true,
  cardSort,
}: {
  label: string
  caption?: ReactNode
  toolbar?: ReactNode
  footer?: ReactNode
  scroll?: boolean
  cardSort?: ReactNode
  columns: readonly ChatViewColumn[]
  rows: readonly { key: string; cells: readonly ReactNode[]; action?: ReactNode }[]
  sort: ChatViewSort | null
  onSort?: (key: string) => void
  empty?: ReactNode
}) {
  const acting = rows.some((row) => row.action)
  const compact = columns.length <= 3
  return (
    <ChatViewFrame label={label} caption={caption} toolbar={toolbar} footer={footer}>
      {rows.length === 0 && empty ? (
        empty
      ) : (
        <div
          className={[
            'chat-data__body',
            scroll && 'chat-data__body--scroll',
            compact && 'chat-data__body--keep',
          ]
            .filter(Boolean)
            .join(' ')}
        >
          <table className="chat-data__table">
            <thead>
              <tr>
                {columns.map((column) => {
                  const active = sort?.key === column.key
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      className={column.numeric ? 'chat-data__num' : undefined}
                      aria-sort={
                        active ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined
                      }
                    >
                      {onSort ? (
                        <Button
                          variant="invisible"
                          size="small"
                          className="chat-view-table__sort"
                          onClick={() => onSort(column.key)}
                        >
                          {column.numeric && active && arrow(sort.dir)}
                          {column.label}
                          {!column.numeric && active && arrow(sort.dir)}
                        </Button>
                      ) : (
                        column.label
                      )}
                    </th>
                  )
                })}
                {acting && (
                  <th scope="col" className="chat-view-table__act">
                    <span className="tw:sr-only">Ask</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key}>
                  {row.cells.map((cell, at) => (
                    <td key={at} className={cellClass(columns[at])}>
                      {cell}
                    </td>
                  ))}
                  {acting && <td className="chat-view-table__act">{row.action}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!compact && rows.length > 0 && cardSort && (
        <div className="chat-view-table__card-sort">{cardSort}</div>
      )}
      {!compact && rows.length > 0 && (
        <div className="chat-view-table__cards" role="list" aria-label={label}>
          {rows.map((row) => (
            <div key={row.key} role="listitem" className="chat-view-table__card">
              <span className="chat-view-table__card-head">
                <span className="chat-view-table__card-title">{row.cells[0]}</span>
                {row.action}
              </span>
              <dl className="chat-view-table__card-facts">
                {row.cells.slice(1).map((cell, at) => (
                  <div key={at} className="chat-view-table__card-fact">
                    <dt>{columns[at + 1]?.label}</dt>
                    <dd>{cell}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      )}
    </ChatViewFrame>
  )
}
