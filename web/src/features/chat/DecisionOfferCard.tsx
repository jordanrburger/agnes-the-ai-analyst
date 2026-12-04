import { Badge, Button, ButtonInline, Label, Textarea } from '@keboola/design'
import { XIcon } from '@keboola/design/icons'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { ApiError } from '../../api/errors'
import { ChatCard, ChatCardActions, ChatCardHead } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { IconButton } from '../../patterns/IconButton'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { StateView } from '../../patterns/StateView'
import { errorCode } from './api'
import { currentBrand } from '../../brand'
import type {
  DecisionOffer,
  DecisionOfferApi,
  DecisionOfferEnvelope,
  DecisionOfferKind,
  DecisionSentTo,
} from './decisionOfferApi'

const MAX_NOTE = 500

const brandName = () => currentBrand().full

export const DECISION_OFFER_COPY = {
  get label() {
    return `Something ${brandName()} needs settled`
  },
  answer: 'Answer',
  hide: 'Hide in this chat',
  hideBlocked: 'Send or clear your note first.',
  hideWhileSending: 'Wait until your answer is sent.',
  twoAnswers: 'Two answers',
  notConfirmed: 'Not confirmed yet',
  isRight: (label: string) => `${label} is right`,
  notSure: 'Not sure',
  askSomeone: 'Ask someone',
  notMe: 'Not me',
  stop: "Don't ask me about this",
  appliesToEveryone:
    'You decide questions like this, so your answer becomes the company answer for everyone.',
  get goesToDeciders() {
    return `Your answer goes to the people who decide this. ${brandName()} tells you what they decide.`
  },
  countsTowardSettling:
    "Your answer counts toward settling this. It is settled when the people behind both answers pick the same one, or when an admin or the metric's owner decides.",
  curatorAnswer: 'You look after this knowledge, so your answer counts.',
  get approvesProposal() {
    return `You look after this knowledge, so your answer approves or rejects what a colleague taught ${brandName()}.`
  },
  goesToCurators: 'Your answer goes to the people who look after this knowledge.',
  askedBy: (name: string) => `${name} asks you to decide.`,
  askedByShort: (name: string) => `Asked by ${name}`,
  peopleLoading: 'Finding people who may know…',
  peopleFailed: "Couldn't find people who may know. Pick someone below.",
  nobodyFound: 'Nobody else stands out. Pick someone below.',
  someoneElse: 'Someone else',
  someoneElsePlaceholder: 'Search by name or email',
  noteLabel: 'Note for them (optional)',
  ask: 'Ask',
  asking: 'Sending…',
  sent: (sentTo: DecisionSentTo) =>
    `${brandName()} asks ${sentTo.name} ${channelWords(sentTo.channel)}. You get a notice when they answer.`,
  sentSomewhere: 'Sent. You get a notice when they answer.',
  settled: 'Thanks. That is now the company answer.',
  get confirmed() {
    return `Thanks. ${brandName()} marks it confirmed.`
  },
  get retired() {
    return `Thanks. ${brandName()} won't use it any more.`
  },
  get answered() {
    return `Thanks. Your answer went to the people who decide this. ${brandName()} tells you what they decide.`
  },
  answeredFact: 'Thanks. Your answer went to the people who look after this knowledge.',
  answeredTowardSettling:
    'Thanks. It is settled once the people behind the other answer pick the same one.',
  get disagreed() {
    return `Thanks. This was settled differently before, so ${brandName()} asks the people who decide it to look again.`
  },
  get notSureDone() {
    return `Thanks. ${brandName()} leaves this one for someone else.`
  },
  notMeDone: "Got it. We won't ask you this one again.",
  stopped: "We won't ask you again.",
  gone: 'Someone settled this already. Thanks anyway.',
  notForPerson: "They can't see this one. Pick someone else.",
  failed: "Couldn't send that. Try again.",
} as const

const channelWords = (channel: DecisionSentTo['channel']): string =>
  channel === 'chat'
    ? `in their chat app and in their next ${brandName()} conversation`
    : `in their next ${brandName()} conversation`

const KIND_BADGE: Record<DecisionOfferKind, string> = {
  two_answers: DECISION_OFFER_COPY.twoAnswers,
  rule_vs_definition: DECISION_OFFER_COPY.twoAnswers,
  not_confirmed: DECISION_OFFER_COPY.notConfirmed,
}

type Settled =
  | 'settled'
  | 'answered'
  | 'disagreed'
  | 'not_sure'
  | 'asked'
  | 'not_me'
  | 'stopped'
  | 'gone'

const fromOutcome = (offer: DecisionOffer): Settled | null => {
  switch (offer.outcome) {
    case null:
      return null
    case 'closed':
      return 'gone'
    default:
      return offer.outcome
  }
}

const settledText = (
  settled: Settled,
  offer: DecisionOffer,
  sentTo: DecisionSentTo | null,
  reading: string | null,
) => {
  const fact = offer.kind === 'not_confirmed'
  switch (settled) {
    case 'settled':
      if (!fact) return DECISION_OFFER_COPY.settled
      return reading === 'no' ? DECISION_OFFER_COPY.retired : DECISION_OFFER_COPY.confirmed
    case 'answered':
      if (fact) return DECISION_OFFER_COPY.answeredFact
      return offer.settles_by_agreement
        ? DECISION_OFFER_COPY.answeredTowardSettling
        : DECISION_OFFER_COPY.answered
    case 'disagreed':
      return DECISION_OFFER_COPY.disagreed
    case 'not_sure':
      return DECISION_OFFER_COPY.notSureDone
    case 'asked':
      return sentTo ? DECISION_OFFER_COPY.sent(sentTo) : DECISION_OFFER_COPY.sentSomewhere
    case 'not_me':
      return DECISION_OFFER_COPY.notMeDone
    case 'stopped':
      return DECISION_OFFER_COPY.stopped
    case 'gone':
      return DECISION_OFFER_COPY.gone
  }
}

const GONE_CODES = new Set(['offer_settled', 'item_gone', 'offer_not_found', 'item_not_found'])

const failureCode = (error: unknown): string =>
  error instanceof ApiError && (error.status === 409 || error.status === 404)
    ? errorCode(error)
    : ''

const footnote = (offer: DecisionOffer) => {
  if (offer.kind !== 'not_confirmed') {
    if (offer.binding) return DECISION_OFFER_COPY.appliesToEveryone
    return offer.settles_by_agreement
      ? DECISION_OFFER_COPY.countsTowardSettling
      : DECISION_OFFER_COPY.goesToDeciders
  }
  if (!offer.binding) return DECISION_OFFER_COPY.goesToCurators
  return offer.waits_for_review
    ? DECISION_OFFER_COPY.approvesProposal
    : DECISION_OFFER_COPY.curatorAnswer
}

export type DecisionOfferClient = Pick<
  DecisionOfferApi,
  | 'answerDecisionOffer'
  | 'notSureDecisionOffer'
  | 'notMeDecisionOffer'
  | 'decisionOfferPeople'
  | 'askDecisionOffer'
  | 'stopDecisionOffers'
  | 'searchDecisionPeople'
>

export const decisionOfferPeopleKey = (offerId: string) => ['decision-offer', offerId, 'people']

export const DecisionOfferBody = ({
  offer,
  sentTo = null,
  client,
  onChange,
  onHoldChange,
  headless = false,
}: {
  offer: DecisionOffer
  sentTo?: DecisionSentTo | null
  client: DecisionOfferClient
  onChange?: (next: DecisionOfferEnvelope) => void
  onHoldChange?: (reason: string | null) => void
  headless?: boolean
}) => {
  const [settled, setSettled] = useState<Settled | null>(() => fromOutcome(offer))
  const [sent, setSent] = useState<DecisionSentTo | null>(sentTo)
  const [picked, setPicked] = useState<string | null>(offer.reading)
  const [asking, setAsking] = useState(false)
  const [note, setNote] = useState('')
  const [other, setOther] = useState<PersonOption | null>(null)
  const [error, setError] = useState<string | null>(null)
  const dirty = settled === null && asking && note.trim() !== ''
  const pickerId = useId()
  const noteId = useId()
  const fail = (failure: unknown) => {
    const code = failureCode(failure)
    if (GONE_CODES.has(code)) {
      setSettled('gone')
      return
    }
    setError(
      code === 'item_not_for_person'
        ? DECISION_OFFER_COPY.notForPerson
        : DECISION_OFFER_COPY.failed,
    )
  }
  const done = (next: DecisionOfferEnvelope, fallback: Settled) => {
    onChange?.(next)
    const outcome = next.offer ? fromOutcome(next.offer) : null
    setSettled(outcome ?? fallback)
  }
  const answer = useMutation({
    mutationFn: (reading: string) => client.answerDecisionOffer(offer.offer_id, reading),
    onSuccess: (next, reading) => {
      setPicked(next.offer?.reading ?? reading)
      done(next, offer.binding ? 'settled' : 'answered')
    },
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const notSure = useMutation({
    mutationFn: () => client.notSureDecisionOffer(offer.offer_id),
    onSuccess: (next) => done(next, 'not_sure'),
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const notMe = useMutation({
    mutationFn: () => client.notMeDecisionOffer(offer.offer_id),
    onSuccess: (next) => done(next, 'not_me'),
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const stop = useMutation({
    mutationFn: () => client.stopDecisionOffers(offer.offer_id),
    onSuccess: () => setSettled('stopped'),
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const ask = useMutation({
    mutationFn: (userId: string) => client.askDecisionOffer(offer.offer_id, userId, note.trim()),
    onSuccess: (next) => {
      onChange?.(next)
      setSent(next.sent_to)
      setSettled('asked')
    },
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const people = useQuery({
    queryKey: decisionOfferPeopleKey(offer.offer_id),
    queryFn: () => client.decisionOfferPeople(offer.offer_id),
    enabled: asking && settled === null,
    retry: false,
    staleTime: Infinity,
    meta: { errorShownInline: true },
  })
  const busy =
    answer.isPending || notSure.isPending || notMe.isPending || stop.isPending || ask.isPending
  const hold = busy
    ? DECISION_OFFER_COPY.hideWhileSending
    : dirty
      ? DECISION_OFFER_COPY.hideBlocked
      : null
  useEffect(() => onHoldChange?.(hold), [hold, onHoldChange])
  const run = (action: () => void) => () => {
    setError(null)
    action()
  }
  const twoSided = offer.kind !== 'not_confirmed'
  const askButton = (userId: string, name: string) => (
    <Button
      size="small"
      variant="secondary"
      aria-label={`Ask ${name}`}
      disabled={busy}
      disabledReason={busy ? 'Wait until the last answer is sent.' : undefined}
      onClick={run(() => ask.mutate(userId))}
    >
      {ask.isPending && ask.variables === userId
        ? DECISION_OFFER_COPY.asking
        : DECISION_OFFER_COPY.ask}
    </Button>
  )
  return (
    <section
      aria-label={headless ? undefined : DECISION_OFFER_COPY.label}
      className="tw:flex tw:flex-col tw:gap-3"
    >
      <LeaveGuard dirty={dirty} />
      {!headless && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Badge color={twoSided ? 'warning-subtle' : 'gray-inverse'}>
            {KIND_BADGE[offer.kind]}
          </Badge>
        </div>
      )}
      {!headless && offer.asked_by && (
        <p className="tw:m-0 tw:text-sm">{DECISION_OFFER_COPY.askedBy(offer.asked_by)}</p>
      )}
      {offer.note && <p className="tw:m-0 tw:text-sm tw:italic">“{offer.note}”</p>}
      {!headless && <p className="tw:m-0 tw:font-semibold">{offer.question}</p>}
      {twoSided && (
        <ol className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
          {offer.readings.map((reading) => (
            <li key={reading.label} className="tw:flex tw:gap-2">
              <span className="tw:font-semibold">{reading.label}</span>
              <span className="tw:flex tw:min-w-0 tw:flex-col">
                <span>{reading.statement}</span>
                {reading.source && (
                  <span className="tw:text-sm tw:text-muted-foreground">{reading.source}</span>
                )}
              </span>
            </li>
          ))}
        </ol>
      )}
      {settled ? (
        <p className="tw:m-0 tw:text-sm" role="status">
          {settledText(settled, offer, sent, picked)}
        </p>
      ) : (
        <>
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            {offer.readings.map((reading) => (
              <Button
                key={reading.label}
                size="small"
                variant="secondary"
                disabled={busy}
                onClick={run(() => answer.mutate(reading.label))}
              >
                {twoSided ? DECISION_OFFER_COPY.isRight(reading.label) : reading.statement}
              </Button>
            ))}
            <Button
              size="small"
              variant="secondary"
              disabled={busy}
              onClick={run(() => notSure.mutate())}
            >
              {DECISION_OFFER_COPY.notSure}
            </Button>
            {!asking && (
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                onClick={() => setAsking(true)}
              >
                {DECISION_OFFER_COPY.askSomeone}
              </Button>
            )}
          </div>
          {asking && (
            <div className="tw:flex tw:flex-col tw:gap-3">
              {people.isPending ? (
                <StateView state="loading" message={DECISION_OFFER_COPY.peopleLoading} />
              ) : people.isError ? (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  {DECISION_OFFER_COPY.peopleFailed}
                </p>
              ) : people.data.length === 0 ? (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  {DECISION_OFFER_COPY.nobodyFound}
                </p>
              ) : (
                <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                  {people.data.map((person) => (
                    <li key={person.user_id} className="tw:flex tw:items-center tw:gap-3">
                      <PersonAvatar user={{ name: person.name }} size={28} />
                      <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
                        <span className="tw:font-semibold">{person.name}</span>
                        <span className="tw:text-sm tw:text-muted-foreground">
                          {[person.title, person.reason].filter(Boolean).join(' · ')}
                        </span>
                      </span>
                      {askButton(person.user_id, person.name)}
                    </li>
                  ))}
                </ul>
              )}
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Label htmlFor={pickerId}>{DECISION_OFFER_COPY.someoneElse}</Label>
                <div className="tw:flex tw:items-center tw:gap-2">
                  <div className="tw:min-w-0 tw:flex-1">
                    <PersonPicker
                      id={pickerId}
                      source="decision-offer-people"
                      search={client.searchDecisionPeople}
                      value={other}
                      onChange={setOther}
                      disabled={busy}
                      placeholder={DECISION_OFFER_COPY.someoneElsePlaceholder}
                    />
                  </div>
                  {other && askButton(other.id, other.name || other.email)}
                </div>
              </div>
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Label htmlFor={noteId}>{DECISION_OFFER_COPY.noteLabel}</Label>
                <Textarea
                  id={noteId}
                  value={note}
                  maxLength={MAX_NOTE}
                  disabled={busy}
                  onChange={(event) => setNote(event.target.value)}
                />
              </div>
            </div>
          )}
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{footnote(offer)}</p>
          <div className="tw:flex tw:flex-wrap tw:gap-3">
            <ButtonInline
              className="tw:text-sm"
              disabled={busy}
              onClick={run(() => notMe.mutate())}
            >
              {DECISION_OFFER_COPY.notMe}
            </ButtonInline>
            <ButtonInline className="tw:text-sm" disabled={busy} onClick={run(() => stop.mutate())}>
              {DECISION_OFFER_COPY.stop}
            </ButtonInline>
          </div>
        </>
      )}
      {error && (
        <p className="tw:m-0 tw:text-sm tw:text-destructive" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}

export const DecisionOfferCard = ({
  seed,
  onHide,
  ...body
}: Parameters<typeof DecisionOfferBody>[0] & { seed: string; onHide: () => void }) => {
  const [open, setOpen] = useState(body.offer.outcome !== null)
  const [hold, setHold] = useState<string | null>(null)
  const { offer } = body
  const kind = KIND_BADGE[offer.kind]
  const sub = offer.asked_by
    ? `${kind} · ${DECISION_OFFER_COPY.askedByShort(offer.asked_by)}`
    : kind
  return (
    <ChatCard label={DECISION_OFFER_COPY.label}>
      <ChatCardHead
        mark={<AgentAvatar seed={seed} size={24} kind="default" />}
        title={offer.question}
        sub={sub}
        status={
          <IconButton
            variant="invisible"
            size="icon-sm"
            label={DECISION_OFFER_COPY.hide}
            disabled={hold !== null}
            disabledReason={hold ?? undefined}
            onClick={onHide}
          >
            <XIcon size={16} aria-hidden />
          </IconButton>
        }
      />
      {open ? (
        <DecisionOfferBody key={offer.offer_id} {...body} onHoldChange={setHold} headless />
      ) : (
        <ChatCardActions>
          <Button size="small" variant="secondary" onClick={() => setOpen(true)}>
            {DECISION_OFFER_COPY.answer}
          </Button>
        </ChatCardActions>
      )}
    </ChatCard>
  )
}
