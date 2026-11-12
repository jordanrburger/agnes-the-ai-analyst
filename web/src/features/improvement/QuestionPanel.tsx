import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  ListRow,
  SidePanelSection,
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
import type { Domain, OpenQuestion, OpenQuestionSample, OpenQuestionWording } from './types'
import { pluralize } from '../../patterns/pluralize'

const NO_DOMAIN = ''

export type DomainChoices = Domain[] | 'loading' | 'failed'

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
  return `Admins. Nobody makes company decisions for ${question.domain.name} yet; its curators (${curators.join(', ')}) review memory but can't decide this.`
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
): Fact[] {
  const rows: Fact[] = [
    domainFact(question, domains, handlers),
    { label: 'Who decides', value: owners(question) },
    { label: 'Asked by', value: counts(question.distinct_users, question.conversations) },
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
  if (!canChat || question.status !== 'open') return null
  return (
    <SidePanelSection
      title="Draft an answer"
      description="Agnes researches it with your own tools and drafts an answer with its sources. Nothing is sent or saved until you send the chat and answer the question yourself."
      end={
        <AskAgentLink
          prompt={draftAnswerPrompt(
            question,
            questionLink(window.location.origin, question.question_id),
          )}
          label="Draft with Agnes"
          canChat={canChat}
          size="small"
        />
      }
    />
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
        <Button type="button" size="small" onClick={() => handlers.answer(question)}>
          Answer
        </Button>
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
): IndexAside {
  const grouped = (question?.wordings.length ?? 0) > 1
  const editing = readOnly ? null : handlers
  return {
    open: question !== undefined,
    label: 'Question details',
    onClose: handlers.close,
    title: question?.subject ?? '',
    subtitle:
      question && grouped ? `${question.wordings.length} wordings of one question` : undefined,
    focusKey: question?.question_id,
    bar: question && !readOnly ? bar(question, decisionsOn, handlers) : undefined,
    content: question ? (
      <>
        <FactList layout="properties" facts={facts(question, domains, editing)} />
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
