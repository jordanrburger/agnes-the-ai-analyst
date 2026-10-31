import { StatusMark } from './StatusMark'
import {
  Badge,
  ButtonInline,
  Collapsible,
  InlineStepDetail,
  InlineStepGroup,
  InlineStepLabel,
  MessageBubble,
  Switch,
} from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { CodeBlock } from './CodeBlock'
import { ProseBlock } from './ProseView'
import { StateView } from './StateView'
import { useLookNext } from './look'
import { stepKind, StepKindIcon } from './stepKind'
import {
  buildTurns,
  formatDuration,
  formatTokens,
  formatUsd,
  isErrorCard,
  isInjected,
  toolRuns,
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

function commandOf(input: unknown): string {
  if (typeof input !== 'object' || input === null) return ''
  const command = (input as { command?: unknown }).command
  return typeof command === 'string' ? command : ''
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
        {toolLabel(card)}
        {card.result?.duration_ms != null && (
          <span className="transcript__muted"> · {formatDuration(card.result.duration_ms)}</span>
        )}
      </InlineStepLabel>
      <InlineStepDetail>
        <div className="transcript__tool">
          {card.call === null && (
            <p className="transcript__muted">Result without its call in this transcript.</p>
          )}
          {input !== '' && <CodeBlock label={`${toolLabel(card)} input`} code={input} />}
          {card.result ? (
            <CodeBlock
              label={`${toolLabel(card)} ${error ? 'error' : 'result'}`}
              code={card.result.text}
            />
          ) : (
            <p className="transcript__muted">No result: the call was interrupted.</p>
          )}
        </div>
      </InlineStepDetail>
    </>
  )
}

function ToolRun({ cards, errors }: { cards: ToolCard[]; errors: number }) {
  const [open, setOpen] = useState(false)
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
  if (isInjected(card)) {
    return <CodeBlock label="Injected by the client" code={card.ev.text} />
  }
  return (
    <MessageBubble variant={card.ev.role === 'user' ? 'user' : 'assistant'}>
      <ProseBlock source={card.ev.text} />
    </MessageBubble>
  )
}

function TurnBody({ turn, showTools }: { turn: TranscriptTurn; showTools: boolean }) {
  return (
    <div className="transcript__body">
      {toolRuns(turn.cards).map((run) =>
        run.type === 'card' ? (
          run.card.group === 'text' ? (
            <Message key={run.card.key} card={run.card} />
          ) : null
        ) : showTools ? (
          <ToolRun key={run.key} cards={run.cards} errors={run.errors} />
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
                <TurnBody turn={turn} showTools={showTools} />
              </Collapsible.Content>
            </Collapsible>
          </li>
        ))}
      </ol>
    </div>
  )
}
