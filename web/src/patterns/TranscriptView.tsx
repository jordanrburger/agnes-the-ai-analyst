import { StatusMark } from './StatusMark'
import { copyText } from './useCopy'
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
import { useEffect, useMemo, useState } from 'react'
import { CodeBlock } from './CodeBlock'
import { FactList, type Fact } from './FactList'
import { ProseBlock } from './ProseView'
import { ResultTable } from './ResultTable'
import { StateView } from './StateView'
import { useLookNext } from './look'
import { stepKind, StepKindIcon } from './stepKind'
import {
  axisTicks,
  buildTurns,
  classifyPayload,
  computeWaterfall,
  csvCaption,
  detectCsv,
  errorEventKeys,
  formatDuration,
  formatTokens,
  formatUsd,
  isErrorCard,
  isInjected,
  locateEvent,
  prettyPayload,
  toolLabel,
  toolRuns,
  turnTitle,
  type CardLocation,
  type CsvTable,
  type TextCard,
  type ToolCard,
  type TranscriptEvent,
  type TranscriptTurn,
} from './transcript'
import { pluralWord, pluralize } from './pluralize'

export type { TranscriptEvent } from './transcript'

export interface TranscriptViewProps {
  events: readonly TranscriptEvent[]
  turnCosts?: Readonly<Record<string, number | null>>
  emptyText?: string
  linkable?: boolean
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

interface JsonTreeProps {
  value: unknown
  label: string
  name?: string
  depth?: number
}

const csvField = (name: string | undefined, value: unknown): CsvTable | null =>
  typeof value === 'string' && name !== undefined && /csv/i.test(name) ? detectCsv(value) : null

const entriesOf = (value: object): [string, unknown][] =>
  Array.isArray(value)
    ? value.map((item: unknown, i): [string, unknown] => [String(i), item])
    : Object.entries(value)

function JsonTree({ value, label, name, depth = 0 }: JsonTreeProps) {
  const key =
    name !== undefined ? (
      <span className="transcript__tree-key">{JSON.stringify(name)}: </span>
    ) : null
  const csv = csvField(name, value)
  if (csv) {
    return (
      <div className="transcript__tree-line">
        {key}
        <ResultTable
          label={`${label} ${name}`}
          columns={csv.header}
          rows={csv.rows}
          caption={csvCaption(csv)}
        />
      </div>
    )
  }
  if (value === null || typeof value !== 'object') {
    return (
      <div className="transcript__tree-line">
        {key}
        <span
          className={
            typeof value === 'string' ? 'transcript__tree-string' : 'transcript__tree-literal'
          }
        >
          {JSON.stringify(value) ?? String(value)}
        </span>
      </div>
    )
  }
  const isArray = Array.isArray(value)
  const entries = entriesOf(value)
  return (
    <Collapsible defaultOpen={depth < 2} className="transcript__tree-line">
      {key}
      <Collapsible.Trigger className="transcript__tree-toggle">
        <ChevronRight className="transcript__chevron" aria-hidden />
        {isArray ? `[ ${entries.length} items ]` : `{ ${entries.length} keys }`}
      </Collapsible.Trigger>
      <Collapsible.Content className="transcript__tree-children">
        {entries.map(([k, v]) => (
          <JsonTree
            key={k}
            value={v}
            label={label}
            name={isArray ? undefined : k}
            depth={depth + 1}
          />
        ))}
      </Collapsible.Content>
    </Collapsible>
  )
}

interface TranscriptPayloadProps {
  label: string
  raw: string
}

type PayloadMode = 'tree' | 'table' | 'pretty' | 'raw'

const MODE_LABEL: Record<PayloadMode, string> = {
  tree: 'Tree',
  table: 'Table',
  pretty: 'Pretty',
  raw: 'Raw',
}

function TranscriptPayload({ label, raw }: TranscriptPayloadProps) {
  const shape = useMemo(() => classifyPayload(raw), [raw])
  const pretty = useMemo(() => prettyPayload(raw), [raw])
  const modes = useMemo(
    () =>
      [
        shape.type === 'json' ? 'tree' : null,
        shape.type === 'csv' ? 'table' : null,
        pretty !== raw ? 'pretty' : null,
        'raw',
      ].filter((m): m is PayloadMode => m !== null),
    [shape, pretty, raw],
  )
  const [chosen, setChosen] = useState<PayloadMode | null>(null)
  const mode = chosen !== null && modes.includes(chosen) ? chosen : (modes[0] ?? 'raw')
  const copy = () => copyText(raw)
  return (
    <div>
      {mode === 'tree' && shape.type === 'json' ? (
        <div className="transcript__tree" role="group" aria-label={label}>
          <JsonTree value={shape.value} label={label} />
        </div>
      ) : mode === 'table' && shape.type === 'csv' ? (
        <ResultTable
          label={label}
          columns={shape.header}
          rows={shape.rows}
          caption={csvCaption(shape)}
        />
      ) : (
        <CodeBlock label={label} code={mode === 'pretty' ? pretty : raw} />
      )}
      <span className="transcript__control-links">
        {modes.length > 1 &&
          modes
            .filter((m) => m !== mode)
            .map((m) => (
              <ButtonInline key={m} color="link" onClick={() => setChosen(m)}>
                {MODE_LABEL[m]}
              </ButtonInline>
            ))}
        <ButtonInline color="link" onClick={() => void copy()}>
          Copy
        </ButtonInline>
      </span>
    </div>
  )
}

interface TranscriptTimelineProps {
  turns: readonly TranscriptTurn[]
  onPick: (turn: TranscriptTurn) => void
}

const segmentLabel = (turn: TranscriptTurn) =>
  [
    turnTitle(turn),
    turn.wallMs > 0 ? formatDuration(turn.wallMs) : null,
    turn.errorCount ? pluralize(turn.errorCount, 'error') : null,
  ]
    .filter(Boolean)
    .join(' · ')

function TranscriptTimeline({ turns, onPick }: TranscriptTimelineProps) {
  if (turns.length < 2) return null
  const timed = turns.some((t) => t.wallMs > 0)
  return (
    <div className="transcript__timeline" role="group" aria-label="Turns">
      {turns.map((turn) => (
        <button
          key={turn.key}
          type="button"
          className="transcript__timeline-seg"
          data-error={turn.errorCount > 0 ? 'true' : undefined}
          style={{ flexGrow: timed ? Math.max(turn.wallMs, 1) : 1 }}
          title={segmentLabel(turn)}
          aria-label={segmentLabel(turn)}
          onClick={() => onPick(turn)}
        />
      ))}
    </div>
  )
}

interface TurnWaterfallProps {
  turn: TranscriptTurn
  onPick: (cardKey: number) => void
}

const spanLabel = (label: string, durMs: number) => `${label} · ${formatDuration(durMs)}`

const percent = (part: number, total: number) => `${(100 * part) / total}%`

function TurnWaterfall({ turn, onPick }: TurnWaterfallProps) {
  const waterfall = useMemo(() => computeWaterfall(turn.cards), [turn.cards])
  if (waterfall.rows.length === 0) return null
  const total = waterfall.totalMs || 1
  const timed = waterfall.mode === 'timed'
  return (
    <div className="transcript__waterfall" role="group" aria-label={`${turnTitle(turn)} spans`}>
      <div className="transcript__waterfall-row transcript__waterfall-axis" aria-hidden>
        <span>Span</span>
        <span className="transcript__waterfall-ticks">
          {timed ? (
            axisTicks(waterfall.totalMs).map((tick, i) => (
              <span key={i}>{formatDuration(tick)}</span>
            ))
          ) : (
            <span>Timing not recorded</span>
          )}
        </span>
      </div>
      {waterfall.rows.map((row) => (
        <button
          key={row.key}
          type="button"
          className="transcript__waterfall-row"
          aria-label={timed ? spanLabel(row.label, row.durMs) : row.label}
          title={timed ? spanLabel(row.label, row.durMs) : undefined}
          onClick={() => onPick(row.key)}
        >
          <span className="transcript__waterfall-label">{row.label}</span>
          <span className="transcript__waterfall-track">
            <span
              className="transcript__waterfall-bar"
              data-kind={row.kind}
              data-error={row.error ? 'true' : undefined}
              style={{ left: percent(row.startMs, total), width: percent(row.durMs, total) }}
            />
          </span>
        </button>
      ))}
    </div>
  )
}

const anchorId = (key: number) => `ev-${key}`
const turnAnchorId = (index: number) => `turn-${index}`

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
    return copyText(`${origin}${pathname}${search}#${anchorId(eventKey)}`, {
      copied: 'Link copied',
      failed: 'Your browser blocked the clipboard. Copy the address bar instead.',
    }).then((copied) => {
      if (!copied) window.location.hash = anchorId(eventKey)
    })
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

function ToolStep({ card, linkable }: { card: ToolCard; linkable: boolean }) {
  const error = isErrorCard(card)
  const input = rawInput(card.call?.input)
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
          {input !== '' && <TranscriptPayload label={`${toolLabel(card)} input`} raw={input} />}
          {card.result ? (
            <TranscriptPayload
              label={`${toolLabel(card)} ${error ? 'error' : 'result'}`}
              raw={card.result.text}
            />
          ) : (
            <p className="transcript__muted">No result: the call was interrupted.</p>
          )}
          {linkable && (
            <span className="transcript__control-links">
              <CopyLink eventKey={card.key} />
            </span>
          )}
          <Attributes card={card} />
        </div>
      </InlineStepDetail>
    </>
  )
}

function ToolRun({
  cards,
  errors,
  reveal,
  linkable,
}: {
  cards: ToolCard[]
  errors: number
  reveal: number
  linkable: boolean
}) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (reveal > 0) setOpen(true)
  }, [reveal])
  const names = [...new Set(cards.map(toolLabel))].join(', ')
  const label = `${cards.length} tool ${pluralWord(cards.length, 'call')}${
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
          <ToolStep key={card.key} card={card} linkable={linkable} />
        ))}
      </InlineStepGroup>
    </div>
  )
}

function Message({ card, linkable }: { card: TextCard; linkable: boolean }) {
  return (
    <div id={anchorId(card.key)} tabIndex={-1}>
      {isInjected(card) ? (
        <CodeBlock label="Injected by the client" code={card.ev.text} />
      ) : (
        <MessageBubble variant={card.ev.role === 'user' ? 'user' : 'assistant'}>
          <ProseBlock source={card.ev.text} />
        </MessageBubble>
      )}
      {linkable && <CopyLink eventKey={card.key} />}
    </div>
  )
}

function TurnBody({
  turn,
  showTools,
  revealRun,
  onPick,
  linkable,
}: {
  turn: TranscriptTurn
  showTools: boolean
  revealRun: (runKey: number) => number
  onPick: (cardKey: number) => void
  linkable: boolean
}) {
  return (
    <div className="transcript__body">
      <TurnWaterfall turn={turn} onPick={onPick} />
      {toolRuns(turn.cards).map((run) =>
        run.type === 'card' ? (
          run.card.group === 'text' ? (
            <Message key={run.card.key} card={run.card} linkable={linkable} />
          ) : null
        ) : showTools ? (
          <ToolRun
            key={run.key}
            cards={run.cards}
            errors={run.errors}
            reveal={revealRun(run.key)}
            linkable={linkable}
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
        <Badge color="gray-inverse">{pluralize(turn.toolCount, 'tool')}</Badge>
      )}
      {turn.errorCount > 0 && (
        <StatusMark tone="failed" label={pluralize(turn.errorCount, 'error')} />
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
  linkable = true,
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
  const openTurn = (turn: TranscriptTurn) => {
    toggle(turn.key, true)
    document.getElementById(turnAnchorId(turn.index))?.scrollIntoView({ block: 'start' })
  }

  return (
    <div className="transcript">
      <TranscriptTimeline turns={turns} onPick={openTurn} />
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
            id={turnAnchorId(turn.index)}
            className={`transcript__turn${turn.errorCount ? ' transcript__turn--error' : ''}`}
          >
            <Collapsible open={isOpen(turn.key)} onOpenChange={(v) => toggle(turn.key, v)}>
              <Collapsible.Trigger className="transcript__head">
                <ChevronRight className="transcript__chevron" aria-hidden />
                <span className="transcript__title">{turnTitle(turn)}</span>
                <TurnChips turn={turn} cost={turnCosts[turn.key]} />
                {(turn.prompt ?? turn.reply) && (
                  <span className="transcript__preview">{turn.prompt ?? turn.reply}</span>
                )}
              </Collapsible.Trigger>
              <Collapsible.Content>
                <TurnBody
                  turn={turn}
                  showTools={showTools}
                  revealRun={revealRun}
                  onPick={(cardKey) => reveal(locateEvent(turns, cardKey))}
                  linkable={linkable}
                />
              </Collapsible.Content>
            </Collapsible>
          </li>
        ))}
      </ol>
    </div>
  )
}
