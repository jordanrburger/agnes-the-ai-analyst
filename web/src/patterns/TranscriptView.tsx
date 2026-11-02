import { StatusMark } from './StatusMark'
import {
  Badge,
  ButtonInline,
  copyToClipboard,
  Collapsible,
  InlineStepDetail,
  InlineStepGroup,
  InlineStepLabel,
  MessageBubble,
  Switch,
} from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useEffect, useMemo, useState } from 'react'
import { CodeBlock } from './CodeBlock'
import { FactList, type Fact } from './FactList'
import { ProseBlock } from './ProseView'
import { StateView } from './StateView'
import { useLookNext } from './look'
import { toast } from './toast'
import { stepKind, StepKindIcon } from './stepKind'
import {
  buildTurns,
  errorEventKeys,
  formatDuration,
  formatTokens,
  formatUsd,
  isErrorCard,
  isInjected,
  locateEvent,
  prettyPayload,
  toolRuns,
  type CardLocation,
  type TextCard,
  type ToolCard,
  type TranscriptEvent,
  type TranscriptTurn,
} from './transcript'

export type { TranscriptEvent } from './transcript'

export interface TranscriptViewProps {
  events: readonly TranscriptEvent[]
  turnCosts?: Readonly<Record<string, number | null>>
  emptyText?: string
}

function toolLabel(card: ToolCard): string {
  return card.call?.tool_name || card.result?.tool_name || 'tool'
}

function inputText(input: unknown): string {
  if (input === undefined || input === null) return ''
  if (typeof input === 'string') return input
  return JSON.stringify(input, null, 2)
}

function rawInput(input: unknown): string {
  if (input === undefined || input === null) return ''
  return typeof input === 'string' ? input : JSON.stringify(input)
}

function commandOf(input: unknown): string {
  if (typeof input !== 'object' || input === null) return ''
  const command = (input as { command?: unknown }).command
  return typeof command === 'string' ? command : ''
}

const anchorId = (key: number) => `ev-${key}`

function Payload({ label, raw, pretty }: { label: string; raw: string; pretty: string }) {
  const [showRaw, setShowRaw] = useState(false)
  const copy = () =>
    copyToClipboard(raw).then(
      () => toast.success('Copied'),
      () => toast.error('Your browser blocked the clipboard. Select the text and copy it.'),
    )
  return (
    <div>
      <CodeBlock label={label} code={showRaw ? raw : pretty} />
      <span className="transcript__control-links">
        {raw !== pretty && (
          <ButtonInline color="link" onClick={() => setShowRaw((v) => !v)}>
            {showRaw ? 'Pretty' : 'Raw'}
          </ButtonInline>
        )}
        <ButtonInline color="link" onClick={() => void copy()}>
          Copy
        </ButtonInline>
      </span>
    </div>
  )
}

function attributeFacts(card: ToolCard): Fact[] {
  const source = card.call ?? card.result
  const usage = source?.usage
  const rows: [string, string | number | null | undefined][] = [
    ['Event ID', source?.uuid],
    ['Tool call ID', card.call?.tool_use_id ?? card.result?.tool_use_id],
    ['Duration', card.result?.duration_ms != null ? formatDuration(card.result.duration_ms) : null],
    ['Model', source?.model],
    ['Input tokens', usage?.input],
    ['Output tokens', usage?.output],
    ['Cache read', usage?.cache_read],
    ['Cache written', usage?.cache_creation],
  ]
  return rows
    .filter((row): row is [string, string | number] => row[1] != null && row[1] !== '')
    .map(([label, value]) => ({ label, value: String(value) }))
}

function CopyLink({ eventKey }: { eventKey: number }) {
  const copy = () => {
    const { origin, pathname, search } = window.location
    return copyToClipboard(`${origin}${pathname}${search}#${anchorId(eventKey)}`).then(
      () => toast.success('Link copied'),
      () => {
        window.location.hash = anchorId(eventKey)
        toast.error('Your browser blocked the clipboard. Copy the address bar instead.')
      },
    )
  }
  return (
    <ButtonInline color="link" onClick={() => void copy()}>
      Copy link
    </ButtonInline>
  )
}

function Attributes({ card }: { card: ToolCard }) {
  const facts = attributeFacts(card)
  if (facts.length === 0) return null
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline color="link">Attributes</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <FactList facts={facts} />
      </Collapsible.Content>
    </Collapsible>
  )
}

function ToolStep({ card }: { card: ToolCard }) {
  const error = isErrorCard(card)
  const input = inputText(card.call?.input)
  const next = useLookNext()
  const icon = next ? (
    <StepKindIcon kind={stepKind(toolLabel(card), commandOf(card.call?.input))} />
  ) : undefined
  return (
    <>
      <InlineStepLabel
        variant={error ? 'error' : card.result ? 'success' : 'dismissed'}
        icon={icon}
      >
        <span id={anchorId(card.key)} tabIndex={-1}>
          {toolLabel(card)}
        </span>
        {card.result?.duration_ms != null && (
          <span className="transcript__muted"> · {formatDuration(card.result.duration_ms)}</span>
        )}
      </InlineStepLabel>
      <InlineStepDetail>
        <div className="transcript__tool">
          {card.call === null && (
            <p className="transcript__muted">Result without its call in this transcript.</p>
          )}
          {input !== '' && (
            <Payload
              label={`${toolLabel(card)} input`}
              raw={rawInput(card.call?.input)}
              pretty={input}
            />
          )}
          {card.result ? (
            <Payload
              label={`${toolLabel(card)} ${error ? 'error' : 'result'}`}
              raw={card.result.text}
              pretty={prettyPayload(card.result.text)}
            />
          ) : (
            <p className="transcript__muted">No result: the call was interrupted.</p>
          )}
          <span className="transcript__control-links">
            <CopyLink eventKey={card.key} />
          </span>
          <Attributes card={card} />
        </div>
      </InlineStepDetail>
    </>
  )
}

function ToolRun({ cards, errors, reveal }: { cards: ToolCard[]; errors: number; reveal: number }) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (reveal > 0) setOpen(true)
  }, [reveal])
  const names = [...new Set(cards.map(toolLabel))].join(', ')
  const label = `${cards.length} tool ${cards.length === 1 ? 'call' : 'calls'}${
    errors ? `, ${errors} failed` : ''
  }: ${names}`
  return (
    <div className="tailwindcss-preflight transcript__run">
      <InlineStepGroup
        label={label}
        variant={errors ? 'error' : 'success'}
        isExpanded={open}
        onToggle={() => setOpen((v) => !v)}
        surface="var(--ds-surface)"
      >
        {cards.map((card) => (
          <ToolStep key={card.key} card={card} />
        ))}
      </InlineStepGroup>
    </div>
  )
}

function Message({ card }: { card: TextCard }) {
  return (
    <div id={anchorId(card.key)} tabIndex={-1}>
      {isInjected(card) ? (
        <CodeBlock label="Injected by the client" code={card.ev.text} />
      ) : (
        <MessageBubble variant={card.ev.role === 'user' ? 'user' : 'assistant'}>
          <ProseBlock source={card.ev.text} />
        </MessageBubble>
      )}
      <CopyLink eventKey={card.key} />
    </div>
  )
}

function TurnBody({
  turn,
  showTools,
  revealRun,
}: {
  turn: TranscriptTurn
  showTools: boolean
  revealRun: (runKey: number) => number
}) {
  return (
    <div className="transcript__body">
      {toolRuns(turn.cards).map((run) =>
        run.type === 'card' ? (
          run.card.group === 'text' ? (
            <Message key={run.card.key} card={run.card} />
          ) : null
        ) : showTools ? (
          <ToolRun
            key={run.key}
            cards={run.cards}
            errors={run.errors}
            reveal={revealRun(run.key)}
          />
        ) : null,
      )}
    </div>
  )
}

function TurnChips({ turn, cost }: { turn: TranscriptTurn; cost: number | null | undefined }) {
  return (
    <span className="transcript__chips">
      {turn.toolCount > 0 && (
        <Badge color="gray-inverse">
          {turn.toolCount} {turn.toolCount === 1 ? 'tool' : 'tools'}
        </Badge>
      )}
      {turn.errorCount > 0 && (
        <StatusMark
          tone="failed"
          label={`${turn.errorCount} ${turn.errorCount === 1 ? 'error' : 'errors'}`}
        />
      )}
      {turn.tokens !== null && (
        <Badge color="gray-inverse">{formatTokens(turn.tokens)} tokens</Badge>
      )}
      {cost != null && <Badge color="gray-inverse">{formatUsd(cost)}</Badge>}
      {turn.wallMs > 0 && <Badge color="gray-inverse">{formatDuration(turn.wallMs)}</Badge>}
    </span>
  )
}

export function TranscriptView({
  events,
  turnCosts = {},
  emptyText = 'This transcript has no messages.',
}: TranscriptViewProps) {
  const turns = useMemo(() => buildTurns(events), [events])
  const [chosen, setChosen] = useState<ReadonlyMap<string, boolean>>(() => new Map())
  const [allOpen, setAllOpen] = useState<boolean | null>(null)
  const [showTools, setShowTools] = useState(true)
  const [target, setTarget] = useState<{ at: CardLocation; seq: number } | null>(null)
  const errors = useMemo(() => errorEventKeys(turns), [turns])
  const [errorCursor, setErrorCursor] = useState(-1)

  const reveal = (at: CardLocation | null) => {
    if (!at) return
    setChosen((prev) => new Map(prev).set(at.turnKey, true))
    if (at.runKey !== null) setShowTools(true)
    setTarget((prev) => ({ at, seq: (prev?.seq ?? 0) + 1 }))
  }

  useEffect(() => {
    if (!target) return
    let frame = 0
    const land = (tries: number) => {
      const node = document.getElementById(anchorId(target.at.cardKey))
      node?.focus({ preventScroll: true })
      if (node && document.activeElement === node) node.scrollIntoView({ block: 'center' })
      else if (tries > 0) frame = requestAnimationFrame(() => land(tries - 1))
    }
    frame = requestAnimationFrame(() => land(30))
    return () => cancelAnimationFrame(frame)
  }, [target])

  useEffect(() => {
    const follow = () => {
      const match = /^#ev-(\d+)$/.exec(window.location.hash)
      if (match) reveal(locateEvent(turns, Number(match[1])))
    }
    follow()
    window.addEventListener('hashchange', follow)
    return () => window.removeEventListener('hashchange', follow)
  }, [turns])

  const nextError = () => {
    if (errors.length === 0) return
    const next = (errorCursor + 1) % errors.length
    setErrorCursor(next)
    reveal(locateEvent(turns, errors[next] ?? 0))
  }
  const revealRun = (runKey: number) => (target && target.at.runKey === runKey ? target.seq : 0)

  if (turns.length === 0) return <StateView state="empty" message={emptyText} />

  const lastKey = turns[turns.length - 1]?.key
  const isOpen = (key: string) => chosen.get(key) ?? allOpen ?? key === lastKey
  const toggle = (key: string, next: boolean) => setChosen((prev) => new Map(prev).set(key, next))
  const setAll = (next: boolean) => {
    setChosen(new Map())
    setAllOpen(next)
  }

  return (
    <div className="transcript">
      <div className="transcript__controls">
        <Switch checked={showTools} onCheckedChange={setShowTools}>
          Show tool calls
        </Switch>
        <span className="transcript__control-links">
          {errors.length > 0 && (
            <ButtonInline color="link" onClick={nextError}>
              {`Next error (${errors.length})`}
            </ButtonInline>
          )}
          <ButtonInline color="link" onClick={() => setAll(true)}>
            Expand all
          </ButtonInline>
          <ButtonInline color="link" onClick={() => setAll(false)}>
            Collapse all
          </ButtonInline>
        </span>
      </div>
      <ol className="transcript__turns">
        {turns.map((turn) => (
          <li
            key={turn.key}
            className={`transcript__turn${turn.errorCount ? ' transcript__turn--error' : ''}`}
          >
            <Collapsible open={isOpen(turn.key)} onOpenChange={(v) => toggle(turn.key, v)}>
              <Collapsible.Trigger className="transcript__head">
                <ChevronRight className="transcript__chevron" aria-hidden />
                <span className="transcript__title">
                  {turn.index === 0 ? 'Before the first prompt' : `Turn ${turn.index}`}
                </span>
                <TurnChips turn={turn} cost={turnCosts[turn.key]} />
                {(turn.prompt ?? turn.reply) && (
                  <span className="transcript__preview">{turn.prompt ?? turn.reply}</span>
                )}
              </Collapsible.Trigger>
              <Collapsible.Content>
                <TurnBody turn={turn} showTools={showTools} revealRun={revealRun} />
              </Collapsible.Content>
            </Collapsible>
          </li>
        ))}
      </ol>
    </div>
  )
}
