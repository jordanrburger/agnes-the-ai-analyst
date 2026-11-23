import { Button } from '@keboola/design'
import { ArrowLeftIcon, HistoryIcon, MinusIcon, XIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { AgnesSparkle, IconButton, SectionTitle, StateView, useNarrow } from '../../patterns'
import { AgnesIcon } from '../../patterns/icons/AgnesIcon'
import {
  WORKFLOW_FIRST_ASK_MESSAGE,
  WORKFLOW_FRAME_READY_MESSAGE,
  designerSessionsOf,
  proposeChatSrc,
  type DesignerConversation,
} from '../chat/workflowPropose'
import { useToastsAtTop } from '../../patterns/toast'
import { FramedPage } from '../notifications/FramedPage'

export type DesignerView = 'closed' | 'open' | 'minimized'

export interface DesignerDock {
  left: number
  right: number
}

export interface DesignerQuestion {
  text: string
  seq: number
}

const IGNORE = () => undefined
const SURFACE =
  'tw:flex-col tw:overflow-hidden tw:border tw:border-solid tw:border-border tw:rounded-popover tw:shadow-lg tw:bg-popover tw:text-popover-foreground'
const FRAME = 'tw:fixed tw:z-50 tw:flex tw:flex-col tw:justify-end tw:pointer-events-none'
const PHONE_SIZE = 'tw:w-full tw:h-150'
const WIDE_SIZE = 'tw:w-96 tw:max-w-[calc(100vw-1rem)] tw:h-150'
const DOCK =
  'tw:fixed tw:bottom-0 tw:z-50 tw:flex tw:flex-col tw:items-start tw:pb-4 tw:pointer-events-none'
const DOCK_SIZE = 'tw:w-full tw:h-96'
const DOCK_MAX_HEIGHT = 'calc(100dvh - 1rem)'
export const DESIGNER_DOCK_ROOM = {
  open: 'tw:h-96 tw:shrink-0',
  closed: 'tw:h-16 tw:shrink-0',
} as const

export function DesignerBubble({
  artifactId,
  view,
  ask,
  firstAsk = null,
  onFirstAskDropped,
  onOpen,
  onMinimize,
  onClose,
  onMessage,
  dock = null,
}: {
  artifactId: string
  view: DesignerView
  ask: DesignerQuestion | null
  firstAsk?: string | null
  onFirstAskDropped?: () => void
  onOpen: () => void
  onMinimize: () => void
  onClose: () => void
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
  dock?: DesignerDock | null
}) {
  const panelId = useId()
  const titleId = useId()
  const phone = useNarrow()
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const failed = useCallback(() => setUnavailable(true), [])
  const base = `${artifactId}:${ask?.seq ?? 0}:${attempt}`
  const [pick, setPick] = useState<{ base: string; want: DesignerConversation; seq: number }>({
    base: '',
    want: 'current',
    seq: 0,
  })
  const want = pick.base === base ? pick.want : 'current'
  const frameKey = `${base}:${pick.seq}`
  const pendingAsk = want === 'current' ? firstAsk : null
  const [hasEarlier, setHasEarlier] = useState(false)
  const [reported, setReported] = useState<{ key: string; earlier: boolean } | null>(null)
  const viewingEarlier = reported?.key === frameKey ? reported.earlier : want === 'earlier'
  const choose = useCallback(
    (next: DesignerConversation) => {
      if (next === 'new') onFirstAskDropped?.()
      setUnavailable(false)
      setPick((prev) => ({ base, want: next, seq: prev.seq + 1 }))
    },
    [base, onFirstAskDropped],
  )
  const relay = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (
        pendingAsk &&
        message.type === WORKFLOW_FRAME_READY_MESSAGE &&
        message.artifactId === artifactId &&
        source &&
        'postMessage' in source
      ) {
        ;(source as Window).postMessage(
          { type: WORKFLOW_FIRST_ASK_MESSAGE, artifactId, text: pendingAsk },
          window.location.origin,
        )
      }
      const sessions = designerSessionsOf(message, artifactId)
      if (!sessions) {
        onMessage(message, source)
        return
      }
      setHasEarlier(sessions.earlier)
      setReported({ key: frameKey, earlier: sessions.viewing === 'earlier' })
    },
    [artifactId, pendingAsk, frameKey, onMessage],
  )
  const panel = useRef<HTMLElement>(null)
  const bubble = useRef<HTMLButtonElement>(null)
  const seen = useRef(view)
  useEffect(() => {
    const was = seen.current
    seen.current = view
    if (was === view) return
    if (view === 'open') {
      const frame = panel.current?.querySelector('iframe')
      if (frame) frame.focus()
      else panel.current?.focus()
    } else if (was === 'open') bubble.current?.focus()
  }, [view])
  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      onMinimize()
    },
    [onMinimize],
  )
  const mounted = view !== 'closed'
  const open = view === 'open'
  const fullScreen = phone && open
  const anchored = !phone && dock !== null
  const dockLeft = anchored ? dock.left : null
  const dockRight = anchored ? dock.right : null
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = box.current
    const surface = panel.current
    if (!element) return
    if (dockLeft === null || dockRight === null) {
      element.style.removeProperty('left')
      element.style.removeProperty('right')
      surface?.style.removeProperty('max-height')
      return
    }
    element.style.left = `${dockLeft}px`
    element.style.right = `${dockRight}px`
    surface?.style.setProperty('max-height', DOCK_MAX_HEIGHT)
  }, [dockLeft, dockRight, mounted])
  useToastsAtTop(open)
  return (
    <div
      ref={box}
      className={
        fullScreen
          ? `${FRAME} tw:inset-0`
          : anchored
            ? DOCK
            : `${FRAME} tw:inset-y-0 tw:right-0 tw:items-end tw:p-6`
      }
    >
      {mounted && (
        <section
          ref={panel}
          id={panelId}
          role="dialog"
          aria-labelledby={titleId}
          tabIndex={-1}
          hidden={!open}
          className={`${SURFACE} tw:pointer-events-auto ${open ? 'tw:flex' : 'tw:hidden'} ${phone ? PHONE_SIZE : anchored ? DOCK_SIZE : WIDE_SIZE}`}
          onKeyDown={onKeyDown}
        >
          <div className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:border-solid tw:border-border tw:py-2 tw:pr-2 tw:pl-4">
            <AgnesSparkle size={16} />
            <div className="tw:flex tw:min-w-0 tw:flex-1 tw:items-baseline tw:gap-2">
              <SectionTitle id={titleId} className="tw:m-0 tw:text-base tw:font-semibold">
                Designer
              </SectionTitle>
              {viewingEarlier && (
                <span className="tw:text-sm tw:text-muted-foreground">Earlier conversation</span>
              )}
            </div>
            {(hasEarlier || viewingEarlier) && (
              <IconButton
                variant="invisible"
                size="icon-sm"
                label={
                  viewingEarlier ? 'Back to the current conversation' : 'Show earlier conversation'
                }
                onClick={() => choose(viewingEarlier ? 'current' : 'earlier')}
              >
                {viewingEarlier ? (
                  <ArrowLeftIcon size={16} aria-hidden />
                ) : (
                  <HistoryIcon size={16} aria-hidden />
                )}
              </IconButton>
            )}
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="New conversation (the current one becomes the earlier one)"
              onClick={() => choose('new')}
            >
              <AgnesIcon name="new-chat" size={16} />
            </IconButton>
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Minimize the designer"
              aria-controls={panelId}
              onClick={onMinimize}
            >
              <MinusIcon size={16} aria-hidden />
            </IconButton>
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Close the designer"
              onClick={onClose}
            >
              <XIcon size={16} aria-hidden />
            </IconButton>
          </div>
          <div className="tw:min-h-0 tw:flex-1">
            {unavailable ? (
              <StateView
                state="failed"
                message="The designer chat could not be opened here."
                action={
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => {
                      setUnavailable(false)
                      setAttempt((count) => count + 1)
                    }}
                  >
                    Try again
                  </Button>
                }
              />
            ) : (
              <FramedPage
                key={frameKey}
                src={proposeChatSrc(artifactId, want === 'earlier' ? null : ask?.text, want)}
                title="Workflow designer chat"
                onLocation={IGNORE}
                onEscape={onMinimize}
                onUnavailable={failed}
                onMessage={relay}
              />
            )}
          </div>
        </section>
      )}
      {!open && (
        <div className="tw:pointer-events-auto tw:p-1 tw:rounded-popover tw:border tw:border-solid tw:border-border tw:bg-popover tw:shadow-lg">
          <Button
            ref={bubble}
            type="button"
            variant="invisible"
            className="agnes-ai-pill"
            aria-expanded={false}
            aria-controls={mounted ? panelId : undefined}
            onClick={onOpen}
          >
            <AgnesSparkle size={16} />
            Ask the designer
          </Button>
        </div>
      )}
    </div>
  )
}
