import type { CSSProperties, KeyboardEvent, ReactNode } from 'react'
import { formatNumber } from './numberFormat'
import './WeekTimeline.css'

export type WeekTimelineMark = 'done' | 'report' | 'needs' | 'running' | 'next'

export interface WeekTimelineDot {
  key: string
  share: number
  mark: WeekTimelineMark
  label: string
  hint: string
}

export interface WeekTimelineLane {
  key: string
  name: string
  avatar: ReactNode
  dots: WeekTimelineDot[]
}

export interface WeekTimelineFact {
  key: string
  label: string
  count: number
  alert?: boolean
}

const WEEK_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export function WeekTimeline({
  label,
  facts,
  legend,
  today,
  now,
  lanes,
  picked,
  onPick,
  footer,
  announce = false,
}: {
  announce?: boolean
  label: string
  facts: WeekTimelineFact[]
  legend: { mark: WeekTimelineMark; label: string }[]
  today?: number
  now?: number
  lanes: WeekTimelineLane[]
  picked?: string
  onPick: (key: string) => void
  footer?: ReactNode
}) {
  const order = lanes.flatMap((lane) => lane.dots.map((dot) => dot.key))
  const first = order[0]
  const step = (event: KeyboardEvent<HTMLButtonElement>, key: string) => {
    const moves: Record<string, number> = {
      ArrowRight: 1,
      ArrowDown: 1,
      ArrowLeft: -1,
      ArrowUp: -1,
    }
    const move = moves[event.key]
    if (!move) return
    event.preventDefault()
    const next = order[order.indexOf(key) + move]
    if (!next) return
    onPick(next)
    event.currentTarget
      .closest('.week-timeline')
      ?.querySelector<HTMLButtonElement>(`[data-key="${CSS.escape(next)}"]`)
      ?.focus()
  }
  return (
    <figure className="week-timeline" aria-label={label}>
      <div className="week-timeline__head">
        <dl className="week-timeline__tally">
          {facts.map((fact) => (
            <div key={fact.key} data-alert={fact.alert ? '' : undefined}>
              <dt>{fact.label}</dt>
              <dd>{formatNumber(fact.count)}</dd>
            </div>
          ))}
        </dl>
        <ul className="week-timeline__key" aria-label="What the marks mean">
          {legend.map((item) => (
            <li key={item.mark}>
              <span className="week-timeline__dot week-timeline__dot--key" data-mark={item.mark} />
              {item.label}
            </li>
          ))}
        </ul>
      </div>
      <div className="week-timeline__scroll">
        <div className="week-timeline__grid">
          <div className="week-timeline__lane week-timeline__lane--days" aria-hidden="true">
            <span />
            <div className="week-timeline__days">
              {WEEK_DAYS.map((day, i) => (
                <span key={day} data-today={i === today ? '' : undefined}>
                  {day}
                  {i === today && <span className="week-timeline__today-word"> · today</span>}
                </span>
              ))}
            </div>
          </div>
          {lanes.map((lane) => (
            <div key={lane.key} className="week-timeline__lane">
              <span className="week-timeline__name">
                {lane.avatar}
                <span>{lane.name}</span>
              </span>
              <div
                className="week-timeline__track"
                style={
                  today === undefined ? undefined : ({ '--week-today': today } as CSSProperties)
                }
                data-past={today === undefined ? '' : undefined}
              >
                {now !== undefined && (
                  <span
                    className="week-timeline__now"
                    style={{ left: `${now * 100}%` }}
                    aria-hidden="true"
                  />
                )}
                {lane.dots.map((dot) => (
                  <button
                    key={dot.key}
                    type="button"
                    className="week-timeline__dot"
                    data-mark={dot.mark}
                    data-key={dot.key}
                    data-picked={dot.key === picked ? '' : undefined}
                    data-tip={dot.hint}
                    style={{ left: `${dot.share * 100}%` }}
                    aria-label={dot.label}
                    aria-pressed={dot.key === picked}
                    tabIndex={
                      dot.key === (picked && order.includes(picked) ? picked : first) ? 0 : -1
                    }
                    onClick={() => onPick(dot.key)}
                    onKeyDown={(event) => step(event, dot.key)}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
      {footer && (
        <div className="week-timeline__picked" aria-live={announce ? 'polite' : undefined}>
          {footer}
        </div>
      )}
    </figure>
  )
}

export function WeekTimelinePicked({
  avatar,
  title,
  meta,
  action,
}: {
  avatar: ReactNode
  title: string
  meta: string
  action: ReactNode
}) {
  return (
    <>
      {avatar}
      <span className="week-timeline__picked-text">
        <span className="week-timeline__picked-title">{title}</span>
        <span className="week-timeline__picked-meta">{meta}</span>
      </span>
      {action}
    </>
  )
}
