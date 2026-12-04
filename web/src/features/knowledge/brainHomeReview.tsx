import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import type { Bootstrap } from '../../bootstrap'
import { AppLink, FactList, KindTile, type Fact, type IndexAside } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { improvementApi } from '../improvement/api'
import { autopilotOn } from '../improvement/autopilot'
import { CheckMark } from '../improvement/CheckMark'
import { checkState } from '../improvement/check-state'
import { EditStatementDialog } from '../improvement/EditStatementDialog'
import { statementEditMessage } from '../improvement/edit-statement'
import { proposalPath } from '../improvement/paths'
import type { Proposal, ProposalSummary, StatementEditBody } from '../improvement/types'
import { brainHomeOn } from './brainHomeSwitch'
import { brainPageFor, useBrainPages, type BrainPage } from './brainHomePages'
import { useCuratorReview, type CuratorReview } from './curatorReview'
import { subjectHref } from './KnowledgeNav'
import { approvableHere } from './learnedChecks'
import { MEMORY_QUERY_KEY, knowledgeMemoryApi, type KnowledgeMemoryItem } from './memory'
import { PanelBody } from './panelParts'
import type { ReviewItem } from './reviewItems'
import { useTopics } from './useTopics'

const CLOSED: IndexAside = {
  open: false,
  label: 'Item',
  onClose: () => undefined,
  title: '',
  content: null,
}
const EDITABLE = new Set(['drafted', 'unverified', 'verified'])
const MAX_CONVERSATIONS = 3

export interface BrainHomeReview {
  aside: IndexAside
  selectedKey: string | null
  opens: (row: ReviewItem) => boolean
  open: (row: ReviewItem) => boolean
  dialogs: ReactNode
}

interface Target {
  row: ReviewItem
  proposal: ProposalSummary
  current: KnowledgeMemoryItem | undefined
}

function nowText(target: Target): string {
  if (target.current) return target.current.statement
  if (target.proposal.action === 'retire') return 'The stored statement'
  return 'Nothing yet: this would be new'
}

function proposedText(proposal: ProposalSummary): string {
  if (proposal.action === 'retire') return 'Retire it: agents stop using it'
  return proposal.statement
}

function StoredIn({
  proposal,
  names,
  subjects,
  pages,
}: {
  proposal: ProposalSummary
  names: ReadonlyMap<string, string>
  subjects: ReadonlySet<string>
  pages: readonly BrainPage[] | undefined
}) {
  const domains = proposal.domain_ids
    .map((id) => names.get(id))
    .filter((name): name is string => Boolean(name))
  if (domains.length === 0) {
    const company =
      proposal.shared_with.kind === 'everyone' ? brainPageFor(pages, 'Company') : undefined
    return (
      <span>
        <AppLink href="/knowledge/memory">Company memory</AppLink>
        {company ? (
          <>
            {' · '}
            <AppLink href={company.href}>Company Brain page</AppLink>
          </>
        ) : null}
      </span>
    )
  }
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      {domains.map((name) => {
        const page = brainPageFor(pages, name)
        return (
          <span key={name}>
            {subjects.has(name) ? <AppLink href={subjectHref(name)}>{name}</AppLink> : name}
            {page ? (
              <>
                {' · '}
                <AppLink href={page.href}>{`${name} Brain page`}</AppLink>
              </>
            ) : null}
          </span>
        )
      })}
    </span>
  )
}

function From({ proposal, detail }: { proposal: ProposalSummary; detail: Proposal | undefined }) {
  if (proposal.evidence_count === 0) return <span>Added by a reviewer</span>
  const evidence = (detail?.evidence ?? []).filter((e) => !e.withdrawn_at)
  const people = [
    ...new Set(
      evidence.map((e) => e.user_name ?? e.agent_name).filter((n): n is string => Boolean(n)),
    ),
  ]
  const conversations = [
    ...new Map(
      evidence
        .filter((e) => e.conversation_url)
        .map((e) => [e.thread_id ?? e.conversation_url, e] as const),
    ).values(),
  ].slice(0, MAX_CONVERSATIONS)
  const who =
    people.length > 0 ? people.join(', ') : pluralize(proposal.evidence_people, 'person', 'people')
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span>{`${who}, in ${pluralize(proposal.evidence_conversations, 'conversation')}`}</span>
      {conversations.map((e) => (
        <AppLink key={e.id} href={e.conversation_url!}>
          {e.user_name ? `Open the conversation with ${e.user_name}` : 'Open the conversation'}
        </AppLink>
      ))}
    </span>
  )
}

function Checked({ proposal }: { proposal: ProposalSummary }) {
  const state = checkState(proposal)
  if (autopilotOn() || state.kind === 'not_checked') return <span>Not checked</span>
  return <CheckMark proposal={proposal} withReason />
}

function bar(
  target: Target,
  review: CuratorReview,
  onEdit: () => void,
): NonNullable<IndexAside['bar']> {
  const { proposal } = target
  const held = review.checks && !approvableHere(proposal)
  const editable = EDITABLE.has(proposal.status) && proposal.action !== 'retire'
  return {
    buttons: (
      <>
        {held ? (
          review.canOpenReview ? (
            <Button asChild variant="primary" size="small">
              <AppLink href={proposalPath(proposal.id)}>Open in Review</AppLink>
            </Button>
          ) : null
        ) : (
          <Button
            type="button"
            variant="primary"
            size="small"
            disabled={review.busy}
            disabledReason={review.busy ? 'Another decision is being saved.' : undefined}
            onClick={() => review.approve(proposal, target.current ? [target.current.title] : [])}
          >
            {review.verb(proposal)}
          </Button>
        )}
        {proposal.action === 'retire' ? null : (
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={!editable || review.busy}
            disabledReason={
              editable ? undefined : 'Its checks are running. Edit it once they finish.'
            }
            onClick={onEdit}
          >
            Edit
          </Button>
        )}
        <Button
          type="button"
          variant="invisible"
          size="small"
          disabled={review.busy}
          disabledReason={review.busy ? 'Another decision is being saved.' : undefined}
          onClick={() => review.reject(proposal)}
        >
          Reject
        </Button>
      </>
    ),
    menu:
      review.canOpenReview || !review.checks
        ? [{ label: 'Open the full review', href: proposalPath(proposal.id) }]
        : undefined,
  }
}

export function useBrainHomeReview(
  api: ApiClient,
  bootstrap: Bootstrap,
  items: readonly ReviewItem[],
): BrainHomeReview {
  const on = brainHomeOn(bootstrap)
  const client = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const memory = useQuery({
    queryKey: MEMORY_QUERY_KEY,
    queryFn: () => knowledgeMemoryApi(api).list(),
    enabled: on,
    staleTime: 60_000,
  })
  const role = memory.data?.role ?? 'member'
  const reviewer = on && role !== 'member'
  const review = useCuratorReview(api, reviewer, bootstrap)
  const domains = useQuery({
    queryKey: ['improvement', 'domains'],
    queryFn: client.domains,
    enabled: reviewer,
  })
  const topics = useTopics(api, bootstrap)
  const pages = useBrainPages(api, bootstrap)
  const [selected, setSelected] = useState<string | null>(null)
  const [editing, setEditing] = useState<ProposalSummary | null>(null)

  const byItem = useMemo(
    () => new Map((memory.data?.items ?? []).map((item) => [item.id, item])),
    [memory.data],
  )
  const names = useMemo(
    () => new Map((domains.data ?? []).map((d) => [d.id, d.name])),
    [domains.data],
  )
  const subjects = useMemo(
    () => new Set(topics.topics.map((t) => t.area).filter((a): a is string => Boolean(a))),
    [topics.topics],
  )

  const targetOf = (row: ReviewItem): Target | null => {
    if (!reviewer || row.group !== 'learned') return null
    const cut = row.key.indexOf(':')
    const kind = row.key.slice(0, cut)
    const id = row.key.slice(cut + 1)
    const proposal =
      kind === 'lp'
        ? review.decidable(id)
        : kind === 'm'
          ? review.decidable(byItem.get(id)?.review_proposal_id)
          : undefined
    if (!proposal || proposal.target_kind !== 'memory') return null
    return {
      row,
      proposal,
      current: proposal.target_id ? byItem.get(proposal.target_id) : undefined,
    }
  }

  const row = selected ? items.find((r) => r.key === selected) : undefined
  const target = row ? targetOf(row) : null
  const proposalId = target?.proposal.id

  const detail = useQuery({
    queryKey: ['improvement', 'proposal', proposalId],
    queryFn: () => client.proposal(proposalId!),
    enabled: proposalId !== undefined,
  })

  const edit = useMutation({
    mutationFn: ({ id, body }: { id: string; body: StatementEditBody }) =>
      client.editStatement(id, body),
    onSuccess: (result) => {
      setEditing(null)
      toast.success(statementEditMessage(result.checks))
    },
    onError: (error: Error) => toast.error(humanError(error)),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ['improvement'] }),
        queryClient.invalidateQueries({ queryKey: MEMORY_QUERY_KEY }),
      ]),
  })

  if (!on)
    return {
      aside: CLOSED,
      selectedKey: null,
      opens: () => false,
      open: () => false,
      dialogs: null,
    }

  const close = () => setSelected(null)
  const facts: Fact[] = target
    ? [
        { label: 'Now', value: nowText(target) },
        { label: 'Proposed', value: proposedText(target.proposal) },
        {
          label: 'Stored in',
          value: (
            <StoredIn
              proposal={target.proposal}
              names={names}
              subjects={subjects}
              pages={pages.data}
            />
          ),
        },
        { label: 'From', value: <From proposal={target.proposal} detail={detail.data} /> },
        { label: 'Checked', value: <Checked proposal={target.proposal} /> },
      ]
    : []

  const aside: IndexAside = target
    ? {
        open: true,
        label: 'Proposal',
        onClose: close,
        title: target.proposal.title,
        lead: <KindTile kind="memory" tone="memory" size={40} />,
        subtitle: target.current ? 'A change to company memory' : 'New company memory',
        focusKey: target.row.key,
        bar: bar(target, review, () => setEditing(target.proposal)),
        content: (
          <PanelBody>
            <FactList facts={facts} layout="stacked" label="The proposal" />
          </PanelBody>
        ),
      }
    : { ...CLOSED, onClose: close }

  return {
    aside,
    selectedKey: target ? target.row.key : null,
    opens: (r) => targetOf(r) !== null,
    open: (r) => {
      if (!targetOf(r)) return false
      setSelected(r.key)
      return true
    },
    dialogs: (
      <>
        {review.dialogs}
        {editing ? (
          <EditStatementDialog
            proposal={editing}
            busy={edit.isPending}
            canDiscardOriginal={role === 'admin'}
            onCancel={() => setEditing(null)}
            onSave={(body) => edit.mutate({ id: editing.id, body })}
          />
        ) : null}
      </>
    ),
  }
}
