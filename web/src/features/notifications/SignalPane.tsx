import { Button, Tooltip } from '@keboola/design'
import { ChevronLeftIcon, Maximize2Icon, XIcon } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { AppLink, OutcomeView, StateView } from '../../patterns'
import { PaneHostContext } from '../../patterns/PaneHost'
import { RecordTitle } from '../../patterns/RecordTitle'
import type { DayItem } from '../dashboard/dayModel'
import { InboxMark } from './InboxMark'
import { NativePage } from './NativePage'
import { PANE_ID } from './InboxPane'
import { paneContent, type PaneRoute } from './paneContent'
import { PaneSkeleton } from './skeletons'
import { currentBrand } from '../../brand'

export type SignalDay = Extract<DayItem, { kind: 'signal' }>

export const SIGNAL_ROW_PREFIX = 'lead:signal:'

export const isSignalRowId = (id: string | undefined): id is string =>
  !!id && id.startsWith(SIGNAL_ROW_PREFIX)

export function signalPaneContent(href: string, routes: PaneRoute[], origin?: string) {
  return paneContent(
    { kind: 'admin_queue', url: href, frame_url: null, target_id: null },
    routes,
    origin,
  )
}

export const CLEARED_TEXT = 'This check is clear now.'

export function signalWhy(day: SignalDay, cleared = false): string {
  if (cleared) return CLEARED_TEXT
  if (day.signal.failed)
    return `${currentBrand().full} couldn’t run this check. Open it in Admin to see why.`
  return day.signal.blurb
}

const ICON_STYLE = { color: 'var(--ds-text-muted)' } as const
const PANE_STYLE = { height: '100%', minHeight: 0 } as const
const BODY_STYLE = { flex: 1, minHeight: 0, overflow: 'auto' } as const
const WRAP_STYLE = {
  position: 'relative',
  flex: 1,
  minHeight: 0,
  display: 'flex',
  flexDirection: 'column',
} as const
const HOST_STYLE = { position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 2 } as const
const HEADER_STYLE = { height: 48 } as const
const FULL_HEADER_STYLE = { height: 52 } as const
const BACK_STYLE = { width: 44, height: 44, ...ICON_STYLE } as const

export interface SignalPaneProps {
  day: SignalDay | undefined
  loading: boolean
  failed?: boolean
  cleared?: boolean
  onRetry?: () => void
  routes: PaneRoute[]
  fullScreen: boolean
  onClose: () => void
  onLeave: (href: string) => void
}

export function SignalPane({
  day,
  loading,
  failed = false,
  cleared = false,
  onRetry,
  routes,
  fullScreen,
  onClose,
  onLeave,
}: SignalPaneProps) {
  const href = day?.action.href ?? null
  const content = href ? signalPaneContent(href, routes) : null
  const native = content?.kind === 'native' ? content : null
  const [deniedHref, setDeniedHref] = useState<string | null>(null)
  const denied = !!native && deniedHref === native.href
  const [current, setCurrent] = useState<{ from: string; at: string } | null>(null)
  const fullHref = native && current?.from === native.href ? current.at : href
  const [hostElement, setHostElement] = useState<HTMLElement | null>(null)
  const host = useMemo(() => ({ element: hostElement }), [hostElement])
  return (
    <section
      id={PANE_ID}
      tabIndex={-1}
      aria-label={day ? day.title : 'Admin check'}
      data-pane="detail"
      data-signal-pane={day?.signal.key ?? ''}
      data-signal-cleared={cleared || undefined}
      className="tw:flex tw:flex-col"
      style={PANE_STYLE}
    >
      <div
        className={`tw:box-border tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:border-solid tw:border-border ${
          fullScreen ? 'tw:px-2' : 'tw:px-4'
        }`}
        style={fullScreen ? FULL_HEADER_STYLE : HEADER_STYLE}
      >
        {fullScreen && (
          <Button
            variant="invisible"
            size="icon-sm"
            aria-label="Back"
            style={BACK_STYLE}
            onClick={onClose}
          >
            <ChevronLeftIcon aria-hidden size={20} />
          </Button>
        )}
        {day && (
          <InboxMark
            kind="admin_queue"
            targetType={day.signal.key}
            size={20}
            classic={{ size: 20, glyph: 12, radius: 6 }}
          />
        )}
        {day && (
          <RecordTitle variant="bar" title={day.title}>
            {day.title}
          </RecordTitle>
        )}
        <div className="tw:ml-auto tw:flex tw:items-center tw:gap-1">
          {day && fullHref && native && !denied && (
            <Tooltip tooltip="Open in Admin" triggerAsChild>
              <Button asChild variant="invisible" size="icon-sm" style={ICON_STYLE}>
                <AppLink href={fullHref} aria-label="Open in Admin">
                  <Maximize2Icon aria-hidden size={16} />
                </AppLink>
              </Button>
            </Tooltip>
          )}
          {!fullScreen && (
            <Tooltip tooltip="Close · Esc" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-sm"
                aria-label="Close"
                style={ICON_STYLE}
                onClick={onClose}
              >
                <XIcon aria-hidden size={16} />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>
      <div style={WRAP_STYLE}>
        <div className="inbox-pane__body" style={BODY_STYLE}>
          {!day && loading ? (
            <PaneSkeleton />
          ) : !day && failed ? (
            <StateView
              state="failed"
              size="page"
              message="Admin checks could not be loaded."
              action={
                onRetry && (
                  <Button type="button" variant="secondary" size="small" onClick={onRetry}>
                    Try again
                  </Button>
                )
              }
            />
          ) : !day ? (
            <StateView
              state="empty"
              size="page"
              title="Nothing waits here any more"
              message="This admin check is clear now, or it is no longer in your Inbox."
            />
          ) : native ? (
            <div className={fullScreen ? 'tw:p-4' : 'tw:px-6 tw:py-5'}>
              <div className="tw:mb-4 tw:flex tw:flex-col tw:items-start tw:gap-3">
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" data-signal-why>
                  {signalWhy(day, cleared)}
                </p>
                {day.signal.failed && !cleared && (
                  <Button asChild variant="secondary" size="small">
                    <AppLink href={fullHref ?? day.action.href}>Open in Admin</AppLink>
                  </Button>
                )}
              </div>
              <PaneHostContext.Provider value={host}>
                <NativePage
                  key={native.href}
                  href={native.href}
                  stylesheets={native.stylesheets}
                  onLocation={(at) => setCurrent({ from: native.href, at })}
                  onLeave={onLeave}
                  onUnavailable={(unavailable) => {
                    if (unavailable) setDeniedHref(native.href)
                  }}
                />
              </PaneHostContext.Provider>
            </div>
          ) : (
            <OutcomeView
              mark={
                <InboxMark
                  kind="admin_queue"
                  targetType={day.signal.key}
                  size={44}
                  classic={{ size: 64, glyph: 28, radius: 16 }}
                />
              }
              title={day.title}
              description={signalWhy(day, cleared)}
              actions={
                <Button asChild variant="primary" size="small">
                  <AppLink href={day.action.href}>Open in Admin</AppLink>
                </Button>
              }
              footnote="Only admins see this check."
            />
          )}
        </div>
        <div ref={setHostElement} data-pane-host style={HOST_STYLE} />
      </div>
    </section>
  )
}
