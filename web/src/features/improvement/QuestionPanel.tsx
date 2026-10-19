import { Button } from '@keboola/design'
import {
  AppLink,
  FactList,
  ListRow,
  SidePanelSection,
  Timestamp,
  type Fact,
  type IndexAside,
} from '../../patterns'
import { newRequestPath } from '../decisions/requests'
import { decisionPath } from '../decisions/types'
import type { Domain, OpenQuestion, OpenQuestionVariant } from './types'

const NO_DOMAIN = ''

export interface QuestionPanelHandlers {
  answer: (question: OpenQuestion) => void
  dismiss: (question: OpenQuestion) => void
  reopen: (question: OpenQuestion) => void
  split: (variant: OpenQuestionVariant) => void
  unsplit: (variant: OpenQuestionVariant) => void
  setDomain: (question: OpenQuestion, domainId: string | null) => void
  close: () => void
}

function counts(people: number, conversations: number): string {
  return `${people} ${people === 1 ? 'person' : 'people'} · ${conversations} ${
    conversations === 1 ? 'conversation' : 'conversations'
  }`
}

function owners(question: OpenQuestion): string {
  if (!question.domain) return 'Admins, until the question has a domain'
  const names = question.domain.owners.map((owner) => owner.name)
  return names.length > 0
    ? names.join(', ')
    : 'Admins: nobody has decision rights on this domain yet'
}

function facts(question: OpenQuestion, domains: Domain[], handlers: QuestionPanelHandlers): Fact[] {
  const rows: Fact[] = [
    {
      label: 'Domain',
      value: question.domain?.name ?? 'None',
      edit: {
        kind: 'menu',
        current: question.domain?.domain_id ?? NO_DOMAIN,
        options: [
          { value: NO_DOMAIN, label: 'None' },
          ...domains.map((domain) => ({ value: domain.id, label: domain.name })),
        ],
        onChange: (value) => handlers.setDomain(question, value === NO_DOMAIN ? null : value),
      },
    },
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

function VariantRow({
  variant,
  grouped,
  handlers,
}: {
  variant: OpenQuestionVariant
  grouped: boolean
  handlers: QuestionPanelHandlers
}) {
  const action = grouped ? (
    <Button type="button" variant="secondary" size="small" onClick={() => handlers.split(variant)}>
      Split out
    </Button>
  ) : variant.split ? (
    <Button
      type="button"
      variant="secondary"
      size="small"
      onClick={() => handlers.unsplit(variant)}
    >
      Group again
    </Button>
  ) : undefined
  return (
    <ListRow
      interactive={false}
      clamp={20}
      title={variant.subject}
      sub={counts(variant.distinct_users, variant.conversations)}
      note={variant.split ? 'Split out: never grouped with other wordings' : undefined}
      action={action}
    />
  )
}

function actions(question: OpenQuestion, decisionsOn: boolean, handlers: QuestionPanelHandlers) {
  if (question.status === 'decided') return undefined
  if (question.status !== 'open') {
    return (
      <Button
        type="button"
        variant="secondary"
        size="small"
        onClick={() => handlers.reopen(question)}
      >
        Reopen
      </Button>
    )
  }
  return (
    <>
      <Button type="button" size="small" onClick={() => handlers.answer(question)}>
        Answer
      </Button>
      {decisionsOn && (
        <Button asChild variant="secondary" size="small">
          <AppLink href={newRequestPath(question.question_id)}>Request a decision</AppLink>
        </Button>
      )}
      <Button
        type="button"
        variant="secondary"
        size="small"
        onClick={() => handlers.dismiss(question)}
      >
        Dismiss
      </Button>
    </>
  )
}

export function questionAside(
  question: OpenQuestion | undefined,
  domains: Domain[],
  decisionsOn: boolean,
  handlers: QuestionPanelHandlers,
): IndexAside {
  const grouped = (question?.variants.length ?? 0) > 1
  return {
    open: question !== undefined,
    label: 'Question details',
    onClose: handlers.close,
    title: question ? 'Question' : '',
    subtitle:
      question && grouped ? `${question.variants.length} wordings of one question` : undefined,
    focusKey: question?.question_id,
    bar: question ? { buttons: actions(question, decisionsOn, handlers) } : undefined,
    content: question ? (
      <>
        <FactList layout="properties" facts={facts(question, domains, handlers)} />
        <SidePanelSection
          title="Wordings"
          description={
            grouped
              ? 'One answer, dismissal or decision closes every wording. Split out a wording that asks something else.'
              : 'People asked it this way.'
          }
        >
          {question.variants.map((variant) => (
            <VariantRow
              key={variant.question_id}
              variant={variant}
              grouped={grouped}
              handlers={handlers}
            />
          ))}
        </SidePanelSection>
      </>
    ) : null,
  }
}
