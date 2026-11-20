import { Button } from '@keboola/design'
import { MinusIcon, XIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { AgnesSparkle, IconButton, SectionTitle, StateView, useNarrow } from '../../patterns'
import { proposeChatSrc } from '../chat/workflowPropose'
import { useToastsAtTop } from '../../patterns/toast'
import { FramedPage } from '../notifications/FramedPage'

export type DesignerView = 'closed' | 'open' | 'minimized'

export interface DesignerQuestion {
  text: string
  seq: number
}

const IGNORE = () => undefined
const SURFACE =
  'tw:flex tw:flex-col tw:overflow-hidden tw:border tw:border-solid tw:border-border tw:rounded-popover tw:shadow-lg tw:bg-popover tw:text-popover-foreground'

export function DesignerBubble({
  artifactId,
  view,
  ask,
  onOpen,
  onMinimize,
  onClose,
  onMessage,
}: {
  artifactId: string
  view: DesignerView
  ask: DesignerQuestion | null
  onOpen: () => void
  onMinimize: () => void
  onClose: () => void
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
}) {
  const panelId = useId()
  const titleId = useId()
  const phone = useNarrow()
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const failed = useCallback(() => setUnavailable(true), [])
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
  useToastsAtTop(open)
  return (
    <div
      style={{
        position: 'fixed',
        zIndex: 40,
        bottom: phone && open ? 0 : 24,
        right: phone && open ? 0 : 24,
        left: phone && open ? 0 : undefined,
      }}
    >
      {mounted && (
        <section
          ref={panel}
          id={panelId}
          role="dialog"
          aria-labelledby={titleId}
          tabIndex={-1}
          className={SURFACE}
          onKeyDown={onKeyDown}
          style={{
            display: open ? undefined : 'none',
            width: phone ? '100%' : 'min(420px, calc(100vw - 48px))',
            height: phone ? 'min(640px, 85dvh)' : 'min(640px, calc(100dvh - 48px))',
          }}
        >
          <div className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:border-solid tw:border-border tw:py-2 tw:pr-2 tw:pl-4">
            <AgnesSparkle size={16} />
            <SectionTitle
              id={titleId}
              className="tw:m-0 tw:min-w-0 tw:flex-1 tw:text-base tw:font-semibold"
            >
              Designer
            </SectionTitle>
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
                key={`${artifactId}:${ask?.seq ?? 0}:${attempt}`}
                src={proposeChatSrc(artifactId, ask?.text)}
                title="Workflow designer chat"
                onLocation={IGNORE}
                onEscape={onMinimize}
                onUnavailable={failed}
                onMessage={onMessage}
              />
            )}
          </div>
        </section>
      )}
      {!open && (
        <div className="tw:p-1 tw:rounded-popover tw:border tw:border-solid tw:border-border tw:bg-popover tw:shadow-lg">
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
