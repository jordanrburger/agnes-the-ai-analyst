import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  ListRow,
  SidePanelSection,
  StateView,
  Timestamp,
  type Fact,
  type IndexAside,
  type SidePanelBar,
} from '../../patterns'
import { newRequestPath } from '../decisions/requests'
import { decisionPath } from '../decisions/types'
import { AskAgentLink } from '../wallet/assist/AskAgentLink'
import { draftAnswerPrompt } from './draftPrompt'
import { proposalPath, questionLink } from './paths'
import type {
  Domain,
  OpenQuestion,
  OpenQuestionAskers,
  OpenQuestionSample,
  OpenQuestionWording,
} from './types'
import { pluralize } from '../../patterns/pluralize'
import { useBrand } from '../../brand'

const NO_DOMAIN = ''

export type DomainChoices = Domain[] | 'loading' | 'failed'

export interface DecideContext {
  askers: OpenQuestionAskers | 'loading' | 'failed'
  retryAskers: () => void
  decide: (question: OpenQuestion) => void
}

export interface QuestionPanelHandlers {
  answer: (question: OpenQuestion) => void
  dismiss: (question: OpenQuestion) => void
  reopen: (question: OpenQuestion) => void
  split: (wording: OpenQuestionWording) => void
  unsplit: (wording: OpenQuestionWording) => void
  setDomain: (question: OpenQuestion, domainId: string | null) => void
  merge: (questionIds: string[]) => void
  close: () => void
}

function counts(people: number, conversations: number): string {
  return `${pluralize(people, 'person', 'people')} · ${pluralize(conversations, 'conversation')}`
}

function owners(question: OpenQuestion): string {
  if (!question.domain) return 'Admins, until the question has a domain'
  const names = question.domain.owners.map((owner) => owner.name)
  if (names.length > 0) return names.join(', ')
  const curators = (question.domain.curators ?? []).map((curator) => curator.name)
  if (curators.length === 0) return 'Admins: nobody has decision rights on this domain yet'
  return `Admins. Nobody makes company decisions for ${question.domain.name} yet; its domain owners (${curators.join(', ')}) review company memory but can't decide this.`
}

function domainFact(
  question: OpenQuestion,
  domains: DomainChoices,
  handlers: QuestionPanelHandlers | null,
): Fact {
  const suggested = question.domain_suggested === true
  const value = question.domain
    ? suggested
      ? `${question.domain.name} (suggested)`
      : question.domain.name
    : 'None'
  if (domains === 'loading' || handlers === null) return { label: 'Domain', value }
  if (domains === 'failed') {
    return {
      label: 'Domain',
      value: `${value}. Couldn't load the domains to change it; reload the page to try again.`,
      tone: 'warn',
    }
  }
  return {
    label: 'Domain',
    value,
    edit: {
      kind: 'menu',
      current: suggested ? NO_DOMAIN : (question.domain?.domain_id ?? NO_DOMAIN),
      options: [
        { value: NO_DOMAIN, label: 'None' },
        ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
      ],
      onChange: (next) => handlers.setDomain(question, next === NO_DOMAIN ? null : next),
    },
  }
}

function facts(
  question: OpenQuestion,
  domains: DomainChoices,
  handlers: QuestionPanelHandlers | null,
  deciding: boolean,
): Fact[] {
  const rows: Fact[] = [
    domainFact(question, domains, handlers),
    { label: 'Who decides', value: owners(question) },
    { label: 'Asked by', value: counts(question.distinct_users, question.conversations) },
    ...(deciding
      ? [{ label: 'First asked', value: <Timestamp value={question.first_seen_at} /> }]
      : []),
    { label: 'Last asked', value: <Timestamp value={question.last_seen_at} /> },
  ]
  if (question.status === 'decided' && question.decision_id) {
    rows.push({
      label: 'Decision',
      value: (
        <AppLink href={decisionPath(question.decision_id)}>
          {question.decision_title ?? 'A company decision'}
        </AppLink>
      ),
    })
  }
  return rows
}

function WordingRow({
  wording,
  grouped,
  handlers,
}: {
  wording: OpenQuestionWording
  grouped: boolean
  handlers: QuestionPanelHandlers | null
}) {
  const action = !handlers ? undefined : grouped ? (
    <Button type="button" variant="secondary" size="small" onClick={() => handlers.split(wording)}>
      Split out
    </Button>
  ) : wording.split ? (
    <Button
      type="button"
      variant="secondary"
      size="small"
      onClick={() => handlers.unsplit(wording)}
    >
      Group again
    </Button>
  ) : undefined
  return (
    <ListRow
      interactive={false}
      clamp={20}
      title={wording.subject}
      sub={counts(wording.distinct_users, wording.conversations)}
      note={wording.split ? 'Split out: never grouped with other wordings' : undefined}
      action={action}
    />
  )
}

function SimilarQuestions({
  question,
  handlers,
}: {
  question: OpenQuestion
  handlers: QuestionPanelHandlers
}) {
  const similar = question.suggested_merges
  if (question.status !== 'open' || similar.length === 0) return null
  return (
    <SidePanelSection
      title="Similar questions"
      description="Asked in similar words, so they may be the same question. Nothing is merged until you merge it."
      end={
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() =>
            handlers.merge([question.question_id, ...similar.map((other) => other.question_id)])
          }
        >
          {similar.length === 1 ? 'Merge' : `Merge all ${similar.length + 1}`}
        </Button>
      }
    >
      {similar.map((other) => (
        <ListRow
          key={other.question_id}
          interactive={false}
          clamp={20}
          title={other.subject}
          action={
            similar.length > 1 ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => handlers.merge([question.question_id, other.question_id])}
              >
                Merge
              </Button>
            ) : undefined
          }
        />
      ))}
    </SidePanelSection>
  )
}

function LinkedGaps({ question }: { question: OpenQuestion }) {
  const gaps = question.linked_gaps ?? []
  if (gaps.length === 0) return null
  return (
    <SidePanelSection
      title="Source gaps that would answer it"
      description="Found in the same conversations or worded alike. Fixing the gap at its source answers the question."
    >
      {gaps.map((gap) => (
        <ListRow key={gap.gap_id} href={proposalPath(gap.gap_id)} clamp={20} title={gap.title} />
      ))}
    </SidePanelSection>
  )
}

function sourceLabel(source: string): string {
  return source === ''
    ? 'Conversation'
    : `${source.charAt(0).toUpperCase()}${source.slice(1)} conversation`
}

function DraftWithAgnes({ question, canChat }: { question: OpenQuestion; canChat: boolean }) {
  const brand = useBrand()
  if (!canChat || question.status !== 'open') return null
  return (
    <SidePanelSection
      title="Draft an answer"
      description={`${brand.full} researches it with your own tools and drafts an answer with its sources. Nothing is sent or saved until you send the chat and answer the question yourself.`}
      end={
        <AskAgentLink
          prompt={draftAnswerPrompt(
            question,
            questionLink(window.location.origin, question.question_id),
          )}
          label={`Draft with ${brand.full}`}
          canChat={canChat}
          size="small"
        />
      }
    />
  )
}

const ASKERS_SHOWN = 6

function timesAsked(times: number): string {
  return times === 1 ? 'Asked once' : `Asked ${pluralize(times, 'time')}`
}

function WhoAsked({ context }: { context: DecideContext }) {
  const { askers } = context
  return (
    <SidePanelSection
      title="Who asked"
      description="People you can see asking it, the six who asked most often first. They are told when it is decided."
    >
      {askers === 'loading' ? (
        <StateView state="loading" message="Loading who asked" />
      ) : askers === 'failed' ? (
        <StateView
          state="failed"
          message="Couldn't load who asked."
          action={
            <Button type="button" variant="secondary" size="small" onClick={context.retryAskers}>
              Try again
            </Button>
          }
        />
      ) : (
        <>
          {askers.named.slice(0, ASKERS_SHOWN).map((asker) => (
            <ListRow
              key={asker.user_id}
              interactive={false}
              title={asker.name}
              sub={
                <>
                  {timesAsked(asker.times)} · first <Timestamp value={asker.first_asked_at} /> ·
                  last <Timestamp value={asker.last_asked_at} />
                </>
              }
            />
          ))}
          {askers.named.length > ASKERS_SHOWN ? (
            <ListRow
              interactive={false}
              title={pluralize(askers.named.length - ASKERS_SHOWN, 'more person', 'more people')}
              sub="Asked fewer times than the people above."
            />
          ) : null}
          {askers.others > 0 ? (
            <ListRow
              interactive={false}
              title={pluralize(askers.others, 'more person', 'more people')}
              sub="Asked in a personal conversation or one kept to a team you are not in, so not named here."
            />
          ) : null}
          {askers.named.length === 0 && askers.others === 0 ? (
            <StateView state="empty" message="No person is recorded as asking it." />
          ) : null}
        </>
      )}
    </SidePanelSection>
  )
}

function ExampleConversations({ samples }: { samples: OpenQuestionSample[] }) {
  if (samples.length === 0) return null
  return (
    <SidePanelSection
      title="Where it was asked"
      description="Recent conversations where people ran into this question."
    >
      {samples.map((sample) => (
        <ListRow
          key={`${sample.source}:${sample.thread_id}`}
          interactive={false}
          title={sourceLabel(sample.source)}
          sub={<Timestamp value={sample.conversation_end} />}
        />
      ))}
    </SidePanelSection>
  )
}

function bar(
  question: OpenQuestion,
  decisionsOn: boolean,
  handlers: QuestionPanelHandlers,
  decide: DecideContext | undefined,
): SidePanelBar | undefined {
  if (question.status === 'decided') return undefined
  if (question.status !== 'open') {
    return {
      buttons: (
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => handlers.reopen(question)}
        >
          Reopen
        </Button>
      ),
    }
  }
  return {
    buttons: (
      <>
        {decisionsOn && (
          <Button asChild variant="secondary" size="small">
            <AppLink href={newRequestPath(question.question_id)}>Request a decision</AppLink>
          </Button>
        )}
        {decide ? (
          <Button type="button" size="small" onClick={() => decide.decide(question)}>
            Decide
          </Button>
        ) : (
          <Button type="button" size="small" onClick={() => handlers.answer(question)}>
            Answer
          </Button>
        )}
      </>
    ),
    menu: [{ label: 'Dismiss', onSelect: () => handlers.dismiss(question) }],
  }
}

export function questionAside(
  question: OpenQuestion | undefined,
  domains: DomainChoices,
  decisionsOn: boolean,
  canChat: boolean,
  handlers: QuestionPanelHandlers,
  readOnly = false,
  decide?: DecideContext,
): IndexAside {
  const grouped = (question?.wordings.length ?? 0) > 1
  const editing = readOnly ? null : handlers
  const deciding = readOnly ? undefined : decide
  return {
    open: question !== undefined,
    label: 'Question details',
    onClose: handlers.close,
    title: question?.subject ?? '',
    subtitle:
      question && grouped ? `${question.wordings.length} wordings of one question` : undefined,
    focusKey: question?.question_id,
    bar: question && !readOnly ? bar(question, decisionsOn, handlers, deciding) : undefined,
    content: question ? (
      <>
        <FactList
          layout="properties"
          facts={facts(question, domains, editing, deciding !== undefined)}
        />
        {deciding && <WhoAsked context={deciding} />}
        <DraftWithAgnes question={question} canChat={canChat && !readOnly} />
        <ExampleConversations samples={question.samples} />
        <LinkedGaps question={question} />
        {editing && <SimilarQuestions question={question} handlers={editing} />}
        <SidePanelSection
          title="Wordings"
          description={
            grouped && !readOnly
              ? 'One answer, dismissal or decision closes every wording. Split out a wording that asks something else.'
              : grouped
                ? 'People asked it these ways.'
                : 'People asked it this way.'
          }
        >
          {question.wordings.map((wording) => (
            <WordingRow
              key={wording.question_id}
              wording={wording}
              grouped={grouped}
              handlers={editing}
            />
          ))}
        </SidePanelSection>
      </>
    ) : null,
  }
}
