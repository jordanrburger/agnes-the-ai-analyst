import { ButtonInline } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useState } from 'react'
import { MarginNote } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { pluralize } from '../../patterns/pluralize'
import type { Exchange, ExchangeEntry } from './agentExchange'
import { exchangeMessages } from './agentExchange'
import type { AssistantIdentity } from './AssistantMessage'
import { AnswerMarkdown } from './AnswerMarkdown'

const lead = (exchange: Exchange) => {
  const count = exchangeMessages(exchange)
  const only = exchange.entries.find((entry) => entry.kind !== 'note')
  if (count > 1) return `${pluralize(count, 'message')} with`
  return only?.kind === 'in' ? 'Message from' : 'Message to'
}

const PREVIEW_CHARS = 600

const preview = (text: string) => {
  if (text.length <= PREVIEW_CHARS) return null
  const paragraphs = text.split(/\n{2,}/)
  let kept = ''
  for (const paragraph of paragraphs) {
    const next = kept ? `${kept}\n\n${paragraph}` : paragraph
    if (next.length > PREVIEW_CHARS) break
    kept = next
  }
  return kept || `${text.slice(0, PREVIEW_CHARS).trimEnd()}…`
}

const CappedMessage = ({ text }: { text: string }) => {
  const [full, setFull] = useState(false)
  const short = preview(text)
  return (
    <>
      <AnswerMarkdown text={short && !full ? short : text} streaming={false} />
      {short && (
        <span>
          <ButtonInline color="link" aria-expanded={full} onClick={() => setFull(!full)}>
            {full ? 'Show less' : 'Show all'}
          </ButtonInline>
        </span>
      )}
    </>
  )
}

const EntryNote = ({
  entry,
  exchange,
  identity,
}: {
  entry: ExchangeEntry
  exchange: Exchange
  identity: AssistantIdentity
}) => {
  const theirs = entry.kind === 'in'
  const mark = theirs ? (
    <AgentAvatar seed={exchange.agent.id ?? exchange.agent.name} size={20} />
  ) : (
    <AgentAvatar seed={identity.seed} size={20} kind={identity.isDefault ? 'default' : 'named'} />
  )
  const label = theirs
    ? exchange.agent.name
    : entry.kind === 'out'
      ? entry.sending
        ? `${identity.name} is writing to ${exchange.agent.name}`
        : `${identity.name} to ${exchange.agent.name}`
      : identity.name
  return (
    <MarginNote mark={mark} label={label}>
      {entry.text ? <CappedMessage text={entry.text} /> : null}
    </MarginNote>
  )
}

export const AgentExchangeLine = ({
  exchange,
  identity,
}: {
  exchange: Exchange
  identity: AssistantIdentity
}) => {
  const [open, setOpen] = useState(false)
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <div className="tw:flex tw:flex-col tw:gap-2" data-agent-exchange>
      <div className="tw:flex tw:justify-center">
        <ButtonInline
          color="muted"
          variant="link-reverse"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-1.5">
            <span>{lead(exchange)}</span>
            <AgentAvatar seed={exchange.agent.id ?? exchange.agent.name} size={18} />
            <span>{exchange.agent.name}</span>
            <Chevron aria-hidden className="tw:size-4" />
          </span>
        </ButtonInline>
      </div>
      {open && (
        <div
          className="tw:flex tw:flex-col tw:gap-1"
          role="list"
          aria-label={`Messages with ${exchange.agent.name}`}
        >
          {exchange.entries.map((entry) => (
            <div key={entry.key} role="listitem">
              <EntryNote entry={entry} exchange={exchange} identity={identity} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
