import { Badge, Button, Label, Select, Tooltip } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import {
  CollapsibleList,
  ConfirmAction,
  ListSearch,
  LongList,
  Note,
  QUICK_FILTER_THRESHOLD,
  matchesAllTerms,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import {
  KEYS,
  type ArtifactDetailApi,
  type Decision,
  type DecisionDraft,
  type DecisionsResponse,
} from './api'
import { commentHeading } from './comments'
import {
  OUTCOME_COLOR,
  createBody,
  emptyForm,
  formFromDecision,
  formFromDraft,
  updateBody,
  type DecisionForm,
} from './decisions'
import { DecisionFormDialog } from './DecisionFormDialog'
import { DecisionRow, decisionAnchor } from './DecisionRow'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'

const DECISIONS_SHOWN = 25

export const FLASH_MS = 2000

const AI_ON = 'Draft decisions from what changed in a version — you review before saving'
const AI_OFF = 'No server-side model is configured — an admin sets one in the AI config'

export interface DecisionsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  data: DecisionsResponse
  canWrite: boolean
  aiAvailable: boolean
  head: number | null | undefined
  liveVersions: number[]
  focus?: { id: string; at: number } | null
  onChanged: () => void
}

export function DecisionsSection({
  client,
  artifactId,
  data,
  canWrite,
  aiAvailable,
  head,
  liveVersions,
  focus,
  onChanged,
}: DecisionsSectionProps) {
  const suggestId = useId()
  const [editing, setEditing] = useState<DecisionForm | null>(null)
  const [deleting, setDeleting] = useState<Decision | null>(null)
  const [from, setFrom] = useState(String(head ?? liveVersions[0] ?? ''))
  const [drafts, setDrafts] = useState<{ version: number; drafts: DecisionDraft[] } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [open, setOpen] = useState<Set<string>>(new Set())
  const { term, setTerm } = useUrlSearchTerm('decisions_q', { count: data.data.length })
  const [showAll, setShowAll] = useState(false)
  const [flash, setFlash] = useState<string | null>(null)
  const [reviewing, setReviewing] = useState<number | null>(null)
  const byId = new Map(data.data.map((d) => [d.id, d]))
  const threads = useQuery({
    queryKey: KEYS.comments(artifactId, 'all'),
    queryFn: () => client.comments(artifactId, 'all'),
    enabled: Boolean(drafts && drafts.drafts.length > 0),
  })
  const threadText = (id: string) => {
    const row = threads.data?.data.find((t) => t.id === id)
    return row ? commentHeading(row) : 'Source details unavailable'
  }

  const save = useMutation({
    mutationFn: (form: DecisionForm) =>
      form.id
        ? client.updateDecision(artifactId, form.id, updateBody(form))
        : client.createDecision(artifactId, createBody(form)),
    onSuccess: () => {
      toast.success('Decision saved')
      setEditing(null)
      if (drafts && reviewing !== null)
        setDrafts({ ...drafts, drafts: drafts.drafts.filter((_, i) => i !== reviewing) })
      setReviewing(null)
      onChanged()
    },
  })
  const remove = useMutation({
    mutationFn: (decision: Decision) => client.deleteDecision(artifactId, decision.id),
    onSuccess: () => {
      toast.success('Decision deleted')
      setDeleting(null)
      onChanged()
    },
  })
  const load = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (decision: Decision) => client.decision(artifactId, decision.id),
    onSuccess: (decision) => setEditing(formFromDecision(decision)),
    onError: (error) => setProblem(`Could not load the decision: ${error.message}`),
  })
  const suggest = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (version: number) => client.suggestDecisions(artifactId, version),
    onSuccess: (result) => {
      setDrafts({ version: result.version, drafts: result.drafts })
      if (result.drafts.length === 0)
        setProblem(`The model found no decision to propose for v${result.version}.`)
    },
    onError: (error) => setProblem(`Could not get suggestions: ${error.message}`),
  })

  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), FLASH_MS)
    return () => window.clearTimeout(timer)
  }, [flash])

  const jump = (id: string) => {
    setOpen((current) => new Set(current).add(id))
    setFlash(id)
    setTerm('')
    if (data.data.findIndex((d) => d.id === id) >= DECISIONS_SHOWN) setShowAll(true)
    requestAnimationFrame(() =>
      document
        .getElementById(decisionAnchor(id))
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' }),
    )
  }

  const handled = useRef<number | null>(null)
  useEffect(() => {
    if (!focus || handled.current === focus.at) return
    handled.current = focus.at
    jump(focus.id)
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        What was decided about this artifact, by whom and why. Decisions are a record beside the
        versions: they can be added after it is final, and never change the document.
      </p>
      {data.data.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">No decisions recorded yet.</p>
      ) : (
        <LongList
          rows={data.data}
          term={term}
          noun={{ one: 'decision', other: 'decisions' }}
          matches={(d, query) => matchesAllTerms([d.title, d.statement, d.rationale], query)}
          searchFrom={QUICK_FILTER_THRESHOLD + 1}
          initialCount={DECISIONS_SHOWN}
          expanded={showAll}
          onExpandedChange={setShowAll}
        >
          {(visible, state) => (
            <div className="tw:flex tw:flex-col">
              {(data.data.length > QUICK_FILTER_THRESHOLD ||
                (term !== '' && data.data.length > 0)) && (
                <ListSearch
                  count={data.data.length}
                  noun={{ one: 'decision', other: 'decisions' }}
                  value={term}
                  onChange={setTerm}
                />
              )}
              {state === 'nothing_found' ? (
                <p className="tw:m-0 tw:text-muted-foreground">No decision matches.</p>
              ) : (
                visible.map((d) => (
                  <DecisionRow
                    key={d.id}
                    decision={d}
                    byId={byId}
                    open={open.has(d.id)}
                    flash={flash === d.id}
                    canWrite={canWrite}
                    loading={load.isPending}
                    onOpenChange={(next) =>
                      setOpen((current) => {
                        const copy = new Set(current)
                        if (next) copy.add(d.id)
                        else copy.delete(d.id)
                        return copy
                      })
                    }
                    onJump={jump}
                    onEdit={() => load.mutate(d)}
                    onDelete={() => setDeleting(d)}
                  />
                ))
              )}
            </div>
          )}
        </LongList>
      )}
      {canWrite && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button variant="secondary" size="small" onClick={() => setEditing(emptyForm())}>
            Record a decision
          </Button>
          {liveVersions.length > 0 && (
            <>
              <Label id={suggestId}>Suggest from</Label>
              <Select
                aria-labelledby={suggestId}
                items={liveVersions.map((n) => ({ value: String(n), label: `v${n}` }))}
                value={from}
                disabled={!aiAvailable}
                onValueChange={(value) => value && setFrom(value)}
              />
              <Tooltip tooltip={aiAvailable && from ? AI_ON : undefined}>
                <span>
                  <Button
                    variant="secondary"
                    size="small"
                    disabled={suggest.isPending}
                    disabledReason={
                      !aiAvailable ? AI_OFF : !from ? 'Pick a version first.' : undefined
                    }
                    onClick={() => {
                      setProblem(null)
                      suggest.mutate(Number(from))
                    }}
                  >
                    {suggest.isPending ? `Reading v${from}...` : 'Suggest'}
                  </Button>
                </span>
              </Tooltip>
            </>
          )}
        </div>
      )}
      {drafts && drafts.drafts.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0 tw:font-semibold">
            Suggested decisions{' '}
            <span className="tw:font-normal tw:text-muted-foreground">
              — nothing is saved until you record one
            </span>
          </p>
          {drafts.drafts.map((draft, index) => (
            <div
              key={index}
              className="tw:flex tw:flex-col tw:gap-1 tw:rounded-md tw:border tw:p-3"
            >
              <span className="tw:flex tw:items-center tw:gap-2">
                <span className="tw:font-semibold">{draft.title}</span>
                <Badge variant="pill" color={OUTCOME_COLOR[draft.outcome]}>
                  {draft.outcome}
                </Badge>
              </span>
              <ProseBlock source={draft.statement} />
              {draft.rationale && <ProseBlock source={draft.rationale} />}
              {draft.source_thread_ids.length > 0 && (
                <CollapsibleList
                  search={{ bounded: 'One disclosure that holds the source comments.' }}
                  label="Source comments"
                  items={[
                    {
                      id: `sources-${index}`,
                      summary: `Based on ${pluralize(draft.source_thread_ids.length, 'comment')}`,
                      detail: (
                        <ul className="tw:m-0 tw:pl-4">
                          {draft.source_thread_ids.map((id) => (
                            <li key={id}>{threadText(id)}</li>
                          ))}
                        </ul>
                      ),
                    },
                  ]}
                />
              )}
              <div className="tw:flex tw:gap-2">
                <Button
                  size="small"
                  onClick={() => {
                    setReviewing(index)
                    setEditing(formFromDraft(draft, drafts.version))
                  }}
                >
                  Review and accept
                </Button>
                <Button
                  variant="invisible"
                  size="small"
                  onClick={() =>
                    setDrafts({ ...drafts, drafts: drafts.drafts.filter((_, i) => i !== index) })
                  }
                >
                  Discard
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
      {problem && <Note tone="warn">{problem}</Note>}
      {editing && (
        <DecisionFormDialog
          initial={editing}
          decisions={data.data}
          liveVersions={liveVersions}
          busy={save.isPending}
          error={save.error ? `Could not save the decision: ${humanError(save.error)}` : undefined}
          onCancel={() => {
            save.reset()
            setReviewing(null)
            setEditing(null)
          }}
          onSave={(form) => save.mutate(form)}
        />
      )}
      {deleting && (
        <ConfirmAction
          open
          title="Delete this decision?"
          body="The record of it is lost."
          confirmLabel="Delete"
          tone="danger"
          busy={remove.isPending}
          error={
            remove.error ? `Could not delete the decision: ${humanError(remove.error)}` : undefined
          }
          onCancel={() => setDeleting(null)}
          onConfirm={() => remove.mutate(deleting)}
        />
      )}
    </div>
  )
}
