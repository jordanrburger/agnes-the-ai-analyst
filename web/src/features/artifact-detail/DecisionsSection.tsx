import { Badge, Button, Label, Select, Tooltip } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { AppLink, CollapsibleList, ConfirmAction, Note } from '../../patterns'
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
  decisionMeta,
  emptyForm,
  formFromDecision,
  formFromDraft,
  updateBody,
  type DecisionForm,
} from './decisions'
import { DecisionFormDialog } from './DecisionFormDialog'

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
  onChanged,
}: DecisionsSectionProps) {
  const suggestId = useId()
  const [editing, setEditing] = useState<DecisionForm | null>(null)
  const [deleting, setDeleting] = useState<Decision | null>(null)
  const [from, setFrom] = useState(String(head ?? liveVersions[0] ?? ''))
  const [drafts, setDrafts] = useState<{ version: number; drafts: DecisionDraft[] } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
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
    mutationFn: (decision: Decision) => client.decision(artifactId, decision.id),
    onSuccess: (decision) => setEditing(formFromDecision(decision)),
    onError: (error) => setProblem(`Could not load the decision: ${error.message}`),
  })
  const suggest = useMutation({
    mutationFn: (version: number) => client.suggestDecisions(artifactId, version),
    onSuccess: (result) => {
      setDrafts({ version: result.version, drafts: result.drafts })
      if (result.drafts.length === 0)
        setProblem(`The model found no decision to propose for v${result.version}.`)
    },
    onError: (error) => setProblem(`Could not get suggestions: ${error.message}`),
  })

  const items = data.data.map((d) => {
    const replaced = d.superseded_by_id ? byId.get(d.superseded_by_id) : undefined
    const replaces = d.supersedes_id ? byId.get(d.supersedes_id) : undefined
    return {
      id: d.id,
      summary: (
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <span className="tw:font-semibold">{d.title}</span>
          <Badge variant="pill" color={OUTCOME_COLOR[d.outcome]}>
            {d.outcome}
          </Badge>
          {d.superseded && (
            <Badge variant="pill" color="gray-inverse">
              superseded
            </Badge>
          )}
          {d.version_number && (
            <Badge variant="pill" color="blue-inverse">
              v{d.version_number}
            </Badge>
          )}
          <span className="tw:text-sm tw:text-muted-foreground">{decisionMeta(d)}</span>
        </span>
      ),
      detail: (
        <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
          {d.statement && <ProseBlock source={d.statement} />}
          {d.rationale && (
            <>
              <p className="tw:m-0 tw:font-semibold">Rationale</p>
              <ProseBlock source={d.rationale} />
            </>
          )}
          {d.superseded_by_id && (
            <p className="tw:m-0">Superseded by {replaced?.title ?? 'a newer decision'}.</p>
          )}
          {d.supersedes_id && (
            <p className="tw:m-0">Replaces {replaces?.title ?? 'an earlier decision'}.</p>
          )}
          {d.source_threads.length > 0 && (
            <>
              <p className="tw:m-0 tw:font-semibold">Comments it came from</p>
              <ul className="tw:m-0 tw:pl-4">
                {d.source_threads.map((source, index) => (
                  <li key={source.id ?? index}>
                    {!source.available ? (
                      'Source comment unavailable'
                    ) : source.url ? (
                      <AppLink href={source.url}>{source.label ?? 'Comment'}</AppLink>
                    ) : (
                      (source.label ?? 'Comment')
                    )}
                    {source.available && source.version_number
                      ? ` · on v${source.version_number}`
                      : ''}
                  </li>
                ))}
              </ul>
            </>
          )}
          {d.recorded_by_name && (
            <p className="tw:m-0 tw:text-muted-foreground">Recorded by {d.recorded_by_name}.</p>
          )}
          {canWrite && (
            <div className="tw:flex tw:gap-2">
              <Button
                variant="secondary"
                size="small"
                disabled={load.isPending}
                onClick={() => load.mutate(d)}
              >
                Edit
              </Button>
              <Button variant="danger" size="small" onClick={() => setDeleting(d)}>
                Delete
              </Button>
            </div>
          )}
        </div>
      ),
    }
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        What was decided about this artifact, by whom and why. Decisions are a record beside the
        versions: they can be added after it is final, and never change the document.
      </p>
      {items.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">No decisions recorded yet.</p>
      ) : (
        <CollapsibleList label="Decisions" items={items} />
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
                onValueChange={(value) => value && setFrom(value)}
              />
              <Tooltip tooltip={aiAvailable ? AI_ON : AI_OFF}>
                <span>
                  <Button
                    variant="secondary"
                    size="small"
                    disabled={!aiAvailable || suggest.isPending || !from}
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
                  label="Source comments"
                  items={[
                    {
                      id: `sources-${index}`,
                      summary: `Based on ${draft.source_thread_ids.length} comment${draft.source_thread_ids.length === 1 ? '' : 's'}`,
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
                  onClick={() => setEditing(formFromDraft(draft, drafts.version))}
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
          error={save.error ? `Could not save the decision: ${save.error.message}` : undefined}
          onCancel={() => {
            save.reset()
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
            remove.error ? `Could not delete the decision: ${remove.error.message}` : undefined
          }
          onCancel={() => setDeleting(null)}
          onConfirm={() => remove.mutate(deleting)}
        />
      )}
    </div>
  )
}
