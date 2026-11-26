import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { ConfirmAction, FactList, Note, type NoteAction, type NoteItem } from '../../patterns'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { ProseInline } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { checkState, checkText } from '../improvement/check-state'
import { proposalPath } from '../improvement/paths'
import { RejectDialog } from '../improvement/RejectDialog'

export type BrainSuggestion = components['schemas']['BrainPageSuggestionOut']

type Decision = 'approve' | 'reject'

export const BRAIN_SUGGESTIONS_PANEL = 'suggestions'

export const SUGGESTED_TEXT = 'Suggested text: '

const suggestionsKey = (artifactId: string) => ['brain-pages', 'suggestions', artifactId] as const

const REFUSALS: Record<string, string> = {
  proposal_not_open: 'Someone decided this change already. Reload the page to see it.',
  statement_changed:
    'Someone edited this suggestion meanwhile. Reload the page and decide on the current wording.',
  target_not_active:
    'The statement it changes was retired meanwhile. Decide this suggestion in Review.',
  not_a_curator: 'Only a curator of every domain it names can decide it. Ask an admin.',
  widening_needs_admin: 'Only an admin can share this statement more widely. Ask an admin.',
}

const DONE: Record<Decision, string> = {
  approve: 'Suggested change accepted',
  reject: 'Suggested change rejected',
}

export function useBrainSuggestions(api: ApiClient, artifactId: string | null) {
  return useQuery({
    queryKey: suggestionsKey(artifactId ?? ''),
    queryFn: async () =>
      (
        await unwrap(
          api.GET('/api/brain-pages/pages/{artifact_id}/suggestions', {
            params: { path: { artifact_id: artifactId ?? '' } },
          }),
        )
      ).suggestions,
    enabled: artifactId !== null,
  })
}

export function suggestionsNotice(count: number, onReview: () => void): NoteItem[] {
  if (count === 0) return []
  return [
    {
      id: 'brain-suggestions',
      tone: 'neutral',
      title: `${pluralize(count, 'suggested change')} on this page ${pluralWord(count, 'waits', 'wait')} for your decision`,
      action: { label: 'Review', onClick: onReview },
    },
  ]
}

interface Refusal {
  text: string
  action?: NoteAction
}

const SHORT = 60

function refusal(error: unknown, row: BrainSuggestion): Refusal {
  const code = apiErrorCode(error)
  const text = (code && REFUSALS[code]) || humanError(error)
  return code === 'target_not_active'
    ? { text, action: { label: 'Open in Review', href: proposalPath(row.proposal_id) } }
    : { text }
}

function shown(row: BrainSuggestion): string {
  const text = (row.proposed_statement || row.current_statement || '').trim()
  return text.length > SHORT ? `${text.slice(0, SHORT - 1)}…` : text
}

function checkWord(row: BrainSuggestion): string {
  return checkText(
    checkState({
      status: row.check_state,
      target_kind: 'memory',
      evaluation: row.evaluation ?? null,
      needs_person: row.needs_person ?? null,
    }),
  )
}

function decisionBody(row: BrainSuggestion, decision: Decision, note: string | null) {
  if (decision === 'reject') return { decision, ...(note ? { note } : {}) }
  return row.action !== 'retire' && row.proposed_statement != null
    ? { decision, expected_statement: row.proposed_statement }
    : { decision }
}

function acceptEffect(row: BrainSuggestion): string {
  if (row.action === 'retire')
    return 'The statement is retired from company memory and leaves this page at its next update.'
  if (row.action === 'create')
    return 'The suggested statement joins company memory and shows on this page at its next update.'
  return 'The suggested statement replaces the current one in company memory and on this page at its next update.'
}

function SuggestionRow({
  row,
  locked,
  error,
  onDecide,
}: {
  row: BrainSuggestion
  locked: boolean
  error: Refusal | null
  onDecide: (decision: Decision) => void
}) {
  const retire = row.action === 'retire'
  const name = shown(row)
  const facts = [
    ...(row.current_statement
      ? [{ label: 'Current statement', value: <ProseInline source={row.current_statement} /> }]
      : []),
    {
      label: 'Suggested',
      value: retire ? (
        'Retire this statement'
      ) : (
        <ProseInline source={row.proposed_statement ?? ''} />
      ),
    },
    { label: 'Checks', value: checkWord(row) },
  ]
  const why = locked ? 'Wait until the decision in progress is saved.' : undefined
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList layout="stacked" facts={facts} />
      {error && (
        <Note tone="danger" action={error.action}>
          {error.text}
        </Note>
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          variant="secondary"
          size="small"
          aria-label={`Accept: ${name}`}
          disabledReason={why}
          onClick={() => onDecide('approve')}
        >
          Accept
        </Button>
        <Button
          variant="secondary"
          size="small"
          aria-label={`Reject: ${name}`}
          disabledReason={why}
          onClick={() => onDecide('reject')}
        >
          Reject
        </Button>
      </div>
    </div>
  )
}

export function BrainSuggestionsPanel({ api, artifactId }: { api: ApiClient; artifactId: string }) {
  const queryClient = useQueryClient()
  const query = useBrainSuggestions(api, artifactId)
  const [asked, setAsked] = useState<{ row: BrainSuggestion; decision: Decision } | null>(null)
  const decide = useMutation({
    mutationFn: (v: { row: BrainSuggestion; decision: Decision; note: string | null }) =>
      unwrap(
        api.PATCH('/api/memory/proposals/{proposal_id}', {
          params: { path: { proposal_id: v.row.proposal_id } },
          body: decisionBody(v.row, v.decision, v.note),
        }),
      ),
    onSuccess: (_result, v) => {
      queryClient.setQueryData<BrainSuggestion[]>(suggestionsKey(artifactId), (rows) =>
        (rows ?? []).filter((row) => row.proposal_id !== v.row.proposal_id),
      )
      toast.success(DONE[v.decision])
    },
    onSettled: () => setAsked(null),
    meta: { errorShownInline: true },
  })
  const rows = query.data ?? []
  if (rows.length === 0) return null
  const failedOn = decide.isError ? decide.variables?.row.proposal_id : undefined
  const send = (note: string | null) => {
    if (asked) decide.mutate({ ...asked, note })
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      {rows.map((row) => (
        <SuggestionRow
          key={row.proposal_id}
          row={row}
          locked={decide.isPending}
          error={failedOn === row.proposal_id ? refusal(decide.error, row) : null}
          onDecide={(decision) => {
            decide.reset()
            setAsked({ row, decision })
          }}
        />
      ))}
      <ConfirmAction
        open={asked?.decision === 'approve'}
        title="Accept this suggested change?"
        body={asked ? acceptEffect(asked.row) : undefined}
        confirmLabel="Accept"
        busyLabel="Accepting…"
        busy={decide.isPending}
        tone="primary"
        onCancel={() => setAsked(null)}
        onConfirm={() => send(null)}
      />
      <RejectDialog
        open={asked?.decision === 'reject'}
        busy={decide.isPending}
        onCancel={() => setAsked(null)}
        onConfirm={send}
      />
    </div>
  )
}
