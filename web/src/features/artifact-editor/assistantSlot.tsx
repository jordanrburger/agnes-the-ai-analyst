import type { AnyExtension } from '@tiptap/core'
import { useRouteContext } from '@tanstack/react-router'
import { useEditorState } from '@tiptap/react'
import { Button, ButtonInline } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { useEffect, useId, useState, useSyncExternalStore, type ReactNode } from 'react'
import { AgnesSparkle, IconButton, Note } from '../../patterns'
import { useBrand } from '../../brand'
import { AssistantPanel } from './assistant/AssistantPanel'
import { EditPreview } from './assistant/editPreview'
import { AssistantTarget } from './assistant/proposal'
import { commentTarget, readSelection } from './assistant/selection'
import { DiagramAnchor } from './assistant/diagram'
import { SlideBreaks } from './assistant/slides'
import { SummaryPreview } from './assistant/summary'
import { QUICK_ACTIONS, storeFor } from './assistant/store'
import { setDocumentCharLimit } from './assistant/summary'
import type { CommentThread } from './api'
import type { QuoteSelector } from './highlight'
import type { EditorSlotContext, PanelTab } from './slots'
import { QUICK_PROMPTS } from '../agnes-panel/quick'
import { passageOf, type EditorAgnes } from './agnesTab'

export const ASSISTANT_TAB = 'agnes'

export function useAssistantSettings(): { enabled: boolean; configured: boolean } {
  const settings = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
  return {
    enabled: settings?.enabled === true,
    configured: settings?.configured === true,
  }
}

function useDocumentLimit(): void {
  const limit = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
    ?.max_document_chars
  useEffect(() => {
    if (limit != null) setDocumentCharLimit(limit)
  }, [limit])
}

export function useAssistantTab(
  context: EditorSlotContext | null,
  agnes: EditorAgnes | null = null,
): PanelTab | null {
  const { enabled, configured } = useAssistantSettings()
  const instanceBrand = useBrand()
  useDocumentLimit()
  const editor = context?.editor ?? null
  const subscribe = context?.onInvalidate
  useEffect(() => {
    if (!enabled || !editor || !subscribe) return undefined
    return subscribe(() =>
      storeFor(editor).drop(
        editor,
        'The document was restored, rebased or reloaded, so the proposal was dropped. Select the text and ask again.',
      ),
    )
  }, [enabled, editor, subscribe])
  if (context && agnes?.panel) {
    const brand = agnes.panel.label
    return agnes.more
      ? {
          value: ASSISTANT_TAB,
          label: brand,
          title: brand,
          fill: true,
          body: (
            <>
              <div className="tw:self-start tw:pb-2">
                <ButtonInline onClick={agnes.back}>
                  <ChevronLeftIcon aria-hidden size={14} />
                  Back
                </ButtonInline>
              </div>
              <AssistantPanel context={context} configured={configured} />
            </>
          ),
        }
      : {
          value: ASSISTANT_TAB,
          label: brand,
          title: brand,
          body: agnes.panel.body,
          footer: agnes.panel.footer,
        }
  }
  if (!enabled || !context) return null
  return {
    value: ASSISTANT_TAB,
    label: instanceBrand.full,
    title: instanceBrand.full,
    fill: true,
    body: <AssistantPanel context={context} configured={configured} />,
  }
}

export function ClassicAssistant({ context }: { context: EditorSlotContext }): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  if (!enabled) return null
  return <AssistantPanel context={context} configured={configured} />
}

export function refreshAssistantChat(context: EditorSlotContext | null): void {
  if (context) storeFor(context.editor).afterPublish(context)
}

export function assistantExtensions(): AnyExtension[] {
  return [AssistantTarget, SlideBreaks, SummaryPreview, EditPreview, DiagramAnchor]
}

export function AssistantBubbleAction({
  context,
  onOpen,
}: {
  context: EditorSlotContext
  onOpen: () => void
}): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  const brand = useBrand()
  if (!context.agnes && (!enabled || !configured)) return null
  const agnes = context.agnes
  if (agnes)
    return (
      <Button
        variant="invisible"
        size="small"
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => agnes.open(passageOf(context.editor))}
      >
        <AgnesSparkle />
        {`Ask ${agnes.brand}`}
      </Button>
    )
  return (
    <IconButton
      label={`Ask ${brand.full}`}
      variant="invisible"
      size="icon-sm"
      onMouseDown={(event) => event.preventDefault()}
      onClick={onOpen}
    >
      <AgnesSparkle />
    </IconButton>
  )
}

export function AssistantBubbleRow({
  context,
  onBack,
}: {
  context: EditorSlotContext
  onBack: () => void
}): ReactNode {
  const brand = useBrand()
  const store = storeFor(context.editor)
  const agnes = context.agnes
  const run = (action: (typeof QUICK_ACTIONS)[number]['value']) => {
    if (agnes) {
      agnes.ask(QUICK_PROMPTS[action], passageOf(context.editor))
      onBack()
      return
    }
    store.send(context, { action })
    context.openPanel(ASSISTANT_TAB)
    onBack()
  }
  const keep = (event: { preventDefault: () => void }) => event.preventDefault()
  return (
    <>
      <IconButton
        label="Back to formatting"
        variant="invisible"
        size="icon-sm"
        onMouseDown={keep}
        onClick={onBack}
      >
        <ChevronLeftIcon aria-hidden size={16} />
      </IconButton>
      {QUICK_ACTIONS.map((item) => (
        <Button
          key={item.value}
          type="button"
          variant="invisible"
          size="small"
          disabled={!!agnes?.busy}
          disabledReason={agnes?.busy ? BUSY(agnes.brand) : undefined}
          onMouseDown={keep}
          onClick={() => run(item.value)}
        >
          {item.label}
        </Button>
      ))}
      <Button
        type="button"
        variant="invisible"
        size="small"
        onMouseDown={keep}
        onClick={() => {
          if (agnes) agnes.open(passageOf(context.editor))
          else context.openPanel(ASSISTANT_TAB)
          onBack()
        }}
      >
        <AgnesSparkle size={14} />
        {agnes ? 'Describe a change…' : `Ask ${brand.full}…`}
      </Button>
    </>
  )
}

const BUSY = (brand: string) => `${brand} is still working on the last request.`

const selectFirst = (brand: string) => `Select the passage first, then ask ${brand} to fix this`

function quoteOf(thread: CommentThread): QuoteSelector | null {
  const raw = thread.selector
  if (!raw || typeof raw.exact !== 'string' || !raw.exact.trim()) return null
  return {
    exact: raw.exact,
    prefix: typeof raw.prefix === 'string' ? raw.prefix : undefined,
    suffix: typeof raw.suffix === 'string' ? raw.suffix : undefined,
  }
}

export function AskAgnesAboutComment({
  context,
  thread,
}: {
  context: EditorSlotContext
  thread: CommentThread
}): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  const brand = useBrand()
  const store = storeFor(context.editor)
  const state = useSyncExternalStore(store.subscribe, store.get)
  const quote = thread.kind === 'document' ? null : quoteOf(thread)
  const selection = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => (quote ? null : readSelection(editor)),
  })
  const [note, setNote] = useState<string | null>(null)
  const hintId = useId()
  const agnes = context.agnes
  if (agnes)
    return (
      <Button
        type="button"
        variant="invisible"
        size="small"
        disabled={context.readiness !== 'ready' || agnes.busy}
        disabledReason={
          agnes.busy
            ? BUSY(agnes.brand)
            : context.readiness !== 'ready'
              ? `${agnes.brand} can’t change the page until it’s saved and editable.`
              : undefined
        }
        onClick={() =>
          agnes.ask(
            `Change the page as this comment asks: “${thread.body ?? ''}”`,
            quote
              ? { exact: quote.exact, prefix: quote.prefix ?? '', suffix: quote.suffix ?? '' }
              : passageOf(context.editor),
          )
        }
      >
        <AgnesSparkle size={14} />
        {`Ask ${agnes.brand} to fix this`}
      </Button>
    )
  if (!enabled || !configured) return null
  const busy = state.phase === 'pending' || context.readiness !== 'ready'
  const needsSelection = !quote && !(selection?.ok ?? false)
  const ask = () => {
    setNote(null)
    const target = commentTarget(context.editor, quote)
    if (!target.ok) {
      setNote(`${target.reason} ${selectFirst(brand.full)}.`)
      return
    }
    store.send(context, { comment: { id: thread.id, range: target.range } })
    context.openPanel(ASSISTANT_TAB)
  }
  return (
    <div className="tw:flex tw:items-center tw:gap-2 tw:flex-wrap">
      <Button
        type="button"
        variant="invisible"
        size="small"
        disabled={busy}
        disabledReason={needsSelection ? selectFirst(brand.full) : undefined}
        aria-describedby={needsSelection || note ? hintId : undefined}
        onClick={ask}
      >
        <AgnesSparkle size={14} />
        Ask {brand.full} to fix this
      </Button>
      {needsSelection && (
        <span id={hintId} style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          {selectFirst(brand.full)}
        </span>
      )}
      {note && (
        <Note tone="warn" id={hintId}>
          {note}
        </Note>
      )}
    </div>
  )
}
