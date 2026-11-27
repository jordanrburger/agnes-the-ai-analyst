import { EmptyState, Kbd } from '@keboola/design'
import { FileQuestion, Inbox, Lock, OctagonAlert, Search } from '@keboola/design/icons'
import { Fragment, isValidElement, type ReactNode } from 'react'
import { SkeletonBlock } from './PageSkeleton'

// The UI vocabulary (tests/test_ui_vocabulary_contract.py) plus loading/not_found,
// the two states the Jinja vocabulary has no need for but a query-backed page does.
export type ViewState = 'loading' | 'empty' | 'nothing_found' | 'blocked' | 'failed' | 'not_found'

export interface StateMessage {
  message: ReactNode
  action?: ReactNode
  title?: string
  icon?: ReactNode
}

export function isStateMessage(value: unknown): value is StateMessage {
  return (
    typeof value === 'object' &&
    value !== null &&
    !isValidElement(value) &&
    !Array.isArray(value) &&
    'message' in value
  )
}

export interface StateViewProps {
  state: ViewState
  message?: ReactNode
  action?: ReactNode
  asRow?: { colSpan: number }
  size?: 'page' | 'inline'
  title?: string
  icon?: ReactNode
  hint?: ReactNode
  titleAs?: 'h1' | 'h3'
}

export interface KeyHint {
  keys: string[]
  label: string
}

export function KeyHints({
  hints,
  align = 'center',
}: {
  hints: KeyHint[]
  align?: 'center' | 'start'
}) {
  return (
    <p className={align === 'start' ? 'state-hints state-hints--start' : 'state-hints'}>
      {hints.map((hint, index) => (
        <Fragment key={hint.label}>
          {index > 0 && (
            <span aria-hidden className="state-hints__dot">
              ·
            </span>
          )}
          <span className="state-hints__item">
            {hint.keys.map((key) => (
              <Kbd key={key}>{key}</Kbd>
            ))}
            <span>{hint.label}</span>
          </span>
        </Fragment>
      ))}
    </p>
  )
}

export const listKeyHints: KeyHint[] = [
  { keys: ['↑', '↓'], label: 'move' },
  { keys: ['↵'], label: 'open' },
  { keys: ['Esc'], label: 'close' },
]

function defaultIcon(state: ViewState): ReactNode {
  if (state === 'nothing_found') return <Search aria-hidden />
  if (state === 'blocked') return <Lock aria-hidden />
  if (state === 'failed') return <OctagonAlert aria-hidden />
  if (state === 'not_found') return <FileQuestion aria-hidden />
  return <Inbox aria-hidden />
}

// Three tones, not six states — mirrors macros/_state.html: `blocked` is the
// one disclosed exception (warn), `failed` must never read as neutral
// (danger), everything else (loading/empty/nothing_found/not_found) is the
// same calm neutral card.
function tone(state: ViewState): 'neutral' | 'warn' | 'danger' {
  if (state === 'blocked') return 'warn'
  if (state === 'failed') return 'danger'
  return 'neutral'
}

export function StateView({
  state,
  message,
  action,
  asRow,
  size = 'inline',
  title,
  icon,
  hint,
  titleAs = 'h3',
}: StateViewProps) {
  if (state === 'loading') {
    const block = <SkeletonBlock label={message} />
    if (!asRow) return block
    return (
      <tr>
        <td colSpan={asRow.colSpan}>{block}</td>
      </tr>
    )
  }
  if (size === 'page' && !asRow) {
    return (
      <div className={`state-page state-page--${tone(state)}`} data-state-kind={state}>
        <EmptyState variant="default" className="state-page__body">
          <EmptyState.Icon className="state-page__icon">
            {icon ?? defaultIcon(state)}
          </EmptyState.Icon>
          {title && titleAs === 'h1' && (
            <h1 className="state-page__title tw:m-0 tw:text-lg tw:leading-7 tw:font-semibold tw:text-foreground">
              {title}
            </h1>
          )}
          {title && titleAs === 'h3' && (
            <EmptyState.Title className="state-page__title">{title}</EmptyState.Title>
          )}
          {message && (
            <EmptyState.Description className="state-page__text">{message}</EmptyState.Description>
          )}
          {action && <EmptyState.Actions>{action}</EmptyState.Actions>}
          {hint && <div className="state-page__hint">{hint}</div>}
        </EmptyState>
      </div>
    )
  }
  const panelTone = tone(state)
  const panel = (
    <div className={`state-panel state-panel--${panelTone}`} data-state-kind={state}>
      {panelTone !== 'neutral' && (
        <span className="state-panel__icon">{icon ?? defaultIcon(state)}</span>
      )}
      <EmptyState variant="compact" className="state-panel__body tw:flex-1">
        {/* `Description` (a `<p>`), not `Title` (an `<h3>`) — this status
            message can land anywhere (a table row, a page body) and must
            never inject a heading into a page's heading order. */}
        <EmptyState.Description className="state-panel__text">{message}</EmptyState.Description>
        {action && <EmptyState.Actions className="tw:shrink-0">{action}</EmptyState.Actions>}
      </EmptyState>
    </div>
  )
  if (!asRow) return panel
  return (
    <tr>
      <td colSpan={asRow.colSpan}>{panel}</td>
    </tr>
  )
}
