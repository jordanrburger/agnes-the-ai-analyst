import { Button, ButtonInline } from '@keboola/design'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction, Note, ResourceChip, StatusMark, type NoteAction } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { focusedBelowClip } from '../../patterns/ReadMore'
import { announceScroll } from '../chat/useStickToBottom'
import { STATUS_WORDS, runStatus } from '../../patterns/statusWords'
import type { ApiClient } from '../../api/client'
import { useCardFix, type CardFix } from '../agent-fixes/useCardFix'
import { plainPreview } from './plainPreview'
import { stopOffText } from '../agents-list/runStop'
import { elapsed } from '../agents-list/when'
import {
  asksApproval,
  chipLook,
  failedWord,
  liveStuck,
  momentOf,
  quietText,
  whenText,
  type RunCardData,
  type RunCardFile,
  type RunCardHandlers,
  type RunCardItem,
} from './runCardModel'

function Files({ files }: { files: RunCardFile[] | undefined }) {
  if (!files || files.length === 0) return null
  return (
    <ul className="run-card__files" aria-label="Files from this run">
      {files.map((file) => (
        <li key={file.url}>
          <ResourceChip
            {...chipLook(file.kind)}
            name={file.name}
            href={file.url}
            size="md"
            download
          />
        </li>
      ))}
    </ul>
  )
}

function cardSource(item: RunCardItem, now: number): string {
  return [
    item.schedule_name || (item.schedule_id ? 'Scheduled run' : 'Run'),
    item.run_now ? 'Run now' : null,
    whenText(item, now),
  ]
    .filter(Boolean)
    .join(' · ')
}

function Source({ item, now, onOpen }: { item: RunCardItem; now: number; onOpen: () => void }) {
  const text = cardSource(item, now)
  return (
    <ButtonInline
      variant="link-reverse"
      className="run-card__source"
      aria-label={`Run details: ${text}`}
      onClick={onOpen}
    >
      {text}
    </ButtonInline>
  )
}

function SplitMeta({ word, children }: { word: ReactNode; children: ReactNode }) {
  return (
    <p className="run-card__meta run-card__meta--split">
      <span>{word}</span>
      <span className="run-card__meta-from">{children}</span>
    </p>
  )
}

function Runs({
  items,
  now,
  withSchedule,
  onDetails,
}: {
  items: RunCardItem[]
  now: number
  withSchedule: boolean
  onDetails: (runId: string) => void
}) {
  return (
    <ul className="run-card__runs">
      {items.map((item) => (
        <li key={item.run_id} data-run-id={item.run_id}>
          <span>
            {withSchedule
              ? `${item.schedule_name || (item.schedule_id ? 'Scheduled run' : 'Run')} · `
              : ''}
            {whenText(item, now)}
          </span>
          <Button variant="invisible" size="small" onClick={() => onDetails(item.run_id)}>
            Run details
          </Button>
        </li>
      ))}
    </ul>
  )
}

export const LONG_REPORT_CHARS = 600
const CLAMP_PX = 240
const FADE_START_PX = 160

function Findings({
  card,
  on,
  reveal = false,
}: {
  card: RunCardData
  on: RunCardHandlers
  reveal?: boolean
}) {
  const item = card.items[0]!
  const text = (item.body || item.summary || '').trim()
  const headline = plainPreview(item.headline || item.schedule_name || 'Run finished')
  const shown = text && text !== (item.headline || '').trim()
  const body = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState(0)
  useLayoutEffect(() => {
    setHeight(body.current?.scrollHeight ?? 0)
  }, [text])
  const long = shown && (height > 0 ? height > CLAMP_PX + 24 : text.length > LONG_REPORT_CHARS)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (reveal) setOpen(true)
  }, [reveal])
  const clamped = long && !open
  return (
    <section className="run-card" data-kind="findings" data-reading>
      <p className="run-card__label">
        <Source item={item} now={card.now} onOpen={() => on.onDetails(item.run_id)} />
      </p>
      <h3 className="run-card__title">{headline}</h3>
      {shown ? (
        <div
          ref={body}
          className={clamped ? 'run-card__body run-card__body--clamped' : 'run-card__body'}
          onFocus={(event) => {
            const el = body.current
            const target = event.target
            if (!clamped || !el || !focusedBelowClip(el, target, FADE_START_PX)) return
            el.scrollTop = 0
            setOpen(true)
            requestAnimationFrame(() => {
              announceScroll(target)
              target.scrollIntoView({ block: 'nearest' })
            })
          }}
        >
          <ProseBlock source={text} />
        </div>
      ) : null}
      {long ? (
        <ButtonInline
          variant="link-reverse"
          className="run-card__more"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? 'Show less' : 'Show full report'}
        </ButtonInline>
      ) : null}
      <Files files={item.files} />
      {card.live ? (
        <div className="run-card__actions">
          <Button variant="secondary" size="small" onClick={() => on.onAsk(item)}>
            Ask about this
          </Button>
        </div>
      ) : null}
    </section>
  )
}

function Meta({ word, rest }: { word: string; rest: string }) {
  return <p className="run-card__meta">{rest ? `${word} · ${rest}` : word}</p>
}

function questionActions(
  item: RunCardItem,
  on: RunCardHandlers,
  live: boolean,
  oneClick: CardFix,
): NoteAction[] {
  if (!asksApproval(item))
    return [{ label: 'Answer', onClick: () => (live ? on.onAsk(item) : on.onDetails(item.run_id)) }]
  const fix = item.error?.fix
  const actions: NoteAction[] = [{ label: 'Review', onClick: () => on.onDetails(item.run_id) }]
  if (oneClick.action) actions.unshift(oneClick.action)
  else if (fix && fix.href && !oneClick.note)
    actions.push({ label: fix.label, href: fix.href, target: '_top' })
  return actions
}

function FixNote({ oneClick }: { oneClick: CardFix }) {
  return oneClick.note ? <p className="run-card__text">{oneClick.note}</p> : null
}

function Question({ card, on, api }: { card: RunCardData; on: RunCardHandlers; api?: ApiClient }) {
  const item = card.items[0]!
  const oneClick = useCardFix(api, item)
  const asked = (item.error && item.error.text) || item.summary || ''
  return (
    <Note tone="warn" actions={questionActions(item, on, card.live, oneClick)}>
      <div className="run-card__note">
        <SplitMeta word={STATUS_WORDS['needs-you']}>
          <Source item={item} now={card.now} onOpen={() => on.onDetails(item.run_id)} />
        </SplitMeta>
        <h3 className="run-card__title">
          {plainPreview(item.headline || item.schedule_name || 'A run needs you')}
        </h3>
        {asked && asked !== item.headline ? <p className="run-card__text">{asked}</p> : null}
        <FixNote oneClick={oneClick} />
      </div>
    </Note>
  )
}

function failedActions(card: RunCardData, on: RunCardHandlers, oneClick: CardFix): NoteAction[] {
  const last = card.items[card.items.length - 1]!
  const fix = last.error?.fix
  const actions: NoteAction[] = []
  if (oneClick.action) actions.push(oneClick.action)
  else if (fix && fix.href && !oneClick.note)
    actions.push({ label: fix.label, href: fix.href, target: '_top' })
  if (last.schedule_id && last.schedule_name && card.live && !fix && !card.busy)
    actions.push({ label: 'Run again', onClick: () => on.onRunAgain(last) })
  const toggle = { label: card.expanded ? 'Hide the runs' : 'Show the runs', onClick: on.onToggle }
  if (card.items.length > 1) actions.push(toggle)
  return actions
}

function Failed({ card, on, api }: { card: RunCardData; on: RunCardHandlers; api?: ApiClient }) {
  const last = card.items[card.items.length - 1]!
  const oneClick = useCardFix(api, last)
  const multiple = card.items.length > 1
  const name = last.schedule_name || (last.schedule_id ? 'Scheduled run' : 'Run')
  const reason =
    (last.error && last.error.text) || plainPreview(last.headline || last.summary || '')
  const fix = last.error?.fix
  return (
    <Note tone="danger" actions={card.working ? undefined : failedActions(card, on, oneClick)}>
      <div className="run-card__note">
        {multiple ? (
          <Meta word={failedWord(card.items, card.now)} rest={name} />
        ) : (
          <SplitMeta word={STATUS_WORDS.failed}>
            <Source item={last} now={card.now} onOpen={() => on.onDetails(last.run_id)} />
          </SplitMeta>
        )}
        <h3 className="run-card__title">{reason || `${name} did not finish`}</h3>
        {fix && !fix.href ? <p className="run-card__text">{`To fix: ${fix.label}`}</p> : null}
        <FixNote oneClick={oneClick} />
        {card.working ? <StatusMark tone="running" /> : null}
        {multiple && card.expanded ? (
          <Runs items={card.items} now={card.now} withSchedule={false} onDetails={on.onDetails} />
        ) : null}
      </div>
    </Note>
  )
}

function LineToggle({
  expanded,
  onToggle,
  children,
}: {
  expanded: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <ButtonInline
      variant="link-reverse"
      color="muted"
      className="run-card__toggle"
      aria-expanded={expanded}
      onClick={onToggle}
    >
      <span>{children}</span>
    </ButtonInline>
  )
}

function Line({ kind, children }: { kind: string; children: ReactNode }) {
  return (
    <div className="run-card run-card--line" data-kind={kind}>
      {children}
    </div>
  )
}

function Fixed({ card }: { card: RunCardData }) {
  const item = card.items[0]!
  return (
    <Line kind="fixed">
      <span>
        {`Failed · fixed by the next run · ${item.schedule_name || (item.schedule_id ? 'Scheduled run' : 'Run')} · ${whenText(item, card.now)}`}
      </span>
    </Line>
  )
}

function Stopped({ card }: { card: RunCardData }) {
  const item = card.items[0]!
  const name = item.schedule_name ? ` · ${item.schedule_name}` : ''
  return (
    <Line kind="stopped">
      <span>{`Stopped${name} · ${whenText(item, card.now)}`}</span>
    </Line>
  )
}

function Waiting({ card, on }: { card: RunCardData; on: RunCardHandlers }) {
  const item = card.items[0]!
  const name = item.schedule_name ? ` · ${item.schedule_name}` : ''
  return (
    <Line kind="waiting">
      <LineToggle expanded={card.expanded} onToggle={on.onToggle}>
        <StatusMark tone="waiting" bare />
        {` ${STATUS_WORDS.waiting}${name} · ${whenText(item, card.now)}`}
      </LineToggle>
      {card.expanded ? (
        <Runs items={card.items} now={card.now} withSchedule onDetails={on.onDetails} />
      ) : null}
    </Line>
  )
}

function startedPhrase(item: RunCardItem, now: number): string {
  const at = whenText(item, now)
  return /^\d/.test(at) ? `at ${at}` : at.replace(/^Yesterday/, 'yesterday')
}

function Live({ card, on }: { card: RunCardData; on: RunCardHandlers }) {
  const [confirming, setConfirming] = useState(false)
  const item = card.items[0]!
  const name = item.schedule_name || (item.schedule_id ? 'Scheduled run' : 'Run')
  const started = item.started_at || momentOf(item)
  const ran = started && item.status !== 'queued' ? elapsed(started, new Date(card.now)) : ''
  const status = runStatus(item.status ?? 'running')
  const stopOff = item.can_cancel === false
  const canStop = card.live && !card.stopping && !stopOff
  const confirm = (
    <ConfirmAction
      open={confirming}
      title="Stop this run?"
      body="It ends at its next safe point."
      confirmLabel="Stop run"
      busy={false}
      onCancel={() => setConfirming(false)}
      onConfirm={() => {
        setConfirming(false)
        on.onStop(item)
      }}
    />
  )
  if (!liveStuck(item, card.now)) {
    return (
      <Line kind="running">
        <span>
          <StatusMark tone={status.tone} bare />{' '}
          {[status.label, name, ran].filter(Boolean).join(' · ')}
        </span>
        {card.stopping ? <span>Stopping…</span> : null}
        {canStop ? (
          <Button variant="invisible" size="small" onClick={() => setConfirming(true)}>
            Stop
          </Button>
        ) : null}
        {confirm}
      </Line>
    )
  }
  return (
    <Note
      tone="warn"
      actions={canStop ? [{ label: 'Stop', onClick: () => setConfirming(true) }] : undefined}
    >
      <div className="run-card__note">
        <Meta word={STATUS_WORDS.stuck} rest={ran} />
        <h3 className="run-card__title">{`${name} has not finished`}</h3>
        <p className="run-card__text">
          {card.stopping || item.cancel_requested
            ? 'Stopping it. It ends at its next safe point.'
            : stopOff
              ? `It started ${startedPhrase(item, card.now)}. ${stopOffText(card.admin === true)}`
              : `It started ${startedPhrase(item, card.now)}. Stop it, then run it again if you still need it.`}
        </p>
      </div>
      {confirm}
    </Note>
  )
}

function Quiet({ card, on }: { card: RunCardData; on: RunCardHandlers }) {
  return (
    <Line kind="quiet">
      <LineToggle expanded={card.expanded} onToggle={on.onToggle}>
        {quietText(card.items, card.now)}
      </LineToggle>
      {card.expanded ? (
        <Runs items={card.items} now={card.now} withSchedule onDetails={on.onDetails} />
      ) : null}
    </Line>
  )
}

function Covered({ card, on }: { card: RunCardData; on: RunCardHandlers }) {
  const last = card.items[card.items.length - 1]!
  const tone = card.type === 'question' ? 'needs-you' : card.type === 'live' ? 'stuck' : 'failed'
  const fix = card.type === 'failed' ? last.error?.fix : undefined
  if (card.type === 'failed' && card.items.length > 1)
    return (
      <Line kind="covered">
        <LineToggle expanded={card.expanded} onToggle={on.onToggle}>
          <StatusMark tone="failed" bare />
          {` ${failedWord(card.items, card.now)} · ${last.schedule_name || 'Scheduled run'}`}
        </LineToggle>
        {fix && !fix.href ? <p className="run-card__text">{`To fix: ${fix.label}`}</p> : null}
        {card.expanded ? (
          <Runs items={card.items} now={card.now} withSchedule={false} onDetails={on.onDetails} />
        ) : null}
      </Line>
    )
  return (
    <Line kind="covered">
      <SplitMeta
        word={
          <>
            <StatusMark tone={tone} bare /> {STATUS_WORDS[tone]}
          </>
        }
      >
        <Source item={last} now={card.now} onOpen={() => on.onDetails(last.run_id)} />
      </SplitMeta>
      {fix && !fix.href ? <p className="run-card__text">{`To fix: ${fix.label}`}</p> : null}
    </Line>
  )
}

function RunCardBody({
  card,
  on,
  api,
  reveal = false,
}: {
  card: RunCardData
  on: RunCardHandlers
  api?: ApiClient
  reveal?: boolean
}) {
  if (card.items.length === 0) return null
  if (
    card.covered &&
    (card.items.length > 1 || !card.expanded) &&
    (card.type === 'question' ||
      card.type === 'failed' ||
      (card.type === 'live' && liveStuck(card.items[0]!, card.now)))
  )
    return <Covered card={card} on={on} />
  switch (card.type) {
    case 'findings':
      return <Findings card={card} on={on} reveal={reveal} />
    case 'finished':
      return <Findings card={card} on={on} reveal={reveal} />
    case 'question':
      return <Question card={card} on={on} api={api} />
    case 'failed':
      return <Failed card={card} on={on} api={api} />
    case 'fixed':
      return <Fixed card={card} />
    case 'stopped':
      return <Stopped card={card} />
    case 'waiting':
      return <Waiting card={card} on={on} />
    case 'live':
      return <Live card={card} on={on} />
    default:
      return <Quiet card={card} on={on} />
  }
}

export function RunCard(props: Parameters<typeof RunCardBody>[0]) {
  const updates = props.card.items.flatMap((item) =>
    (item.background_updates ?? []).filter((update) => update.run_id === item.run_id),
  )
  const reasons: Record<string, string> = {
    too_late: 'The run had already finished.',
    owner_changed: 'The run changed owners.',
    delivery_unconfirmed: 'Delivery could not be confirmed.',
    unavailable: 'The run was unavailable.',
    outcome_not_recorded: 'No delivery outcome was recorded.',
    update_stopped: 'Delivery was stopped.',
  }
  const states = {
    requested: 'Update waiting for delivery.',
    delivered: 'Update delivered to the run.',
    rejected: 'Update was not delivered.',
    unconfirmed: 'Update delivery is unconfirmed.',
  }
  return (
    <>
      <RunCardBody {...props} />
      {updates.length > 0 ? (
        <ul className="run-card__runs" aria-label="Updates for this run">
          {updates.map((update) => (
            <li key={update.update_id}>
              {states[update.state]}
              {update.reason && reasons[update.reason] ? ` ${reasons[update.reason]}` : ''}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  )
}
