import { Alert, Button, Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, FactList, Note, Timestamp } from '../../patterns'
import type { metricsApi } from './api'
import { StateBadge } from './columns'
import { contractOf, draftFrom, fieldsOf, sameDraft, type Draft } from './draft'
import { ListEditor } from './ListEditor'
import {
  ageItems,
  approverLabel,
  asContractFields,
  contractAggregate,
  contractTable,
  DEFAULT_MAX_AGE_S,
  declaredTimeGrains,
  differingFields,
  findingsFor,
  FIELD_LABELS,
  GRAINS,
  previewChanges,
  unplacedFindings,
} from './state'
import type {
  ApprovalBlock,
  ApprovalFinding,
  ApprovalPreview,
  ContractFields,
  EditorMetric,
} from './types'
import { Segmented } from '../../patterns/Segmented'

type Client = ReturnType<typeof metricsApi>

export interface ApprovalEditorProps {
  client: Client
  metric: EditorMetric
  approval: ApprovalBlock
  preview: ApprovalPreview
  refreshPreview: () => Promise<ApprovalPreview | undefined>
  onApproved: (block: ApprovalBlock) => void
  onRevoked: (block: ApprovalBlock) => void
  onDirtyChange: (dirty: boolean) => void
  toast: (message: string, kind?: 'success' | 'error') => void
}

interface Problem {
  findings: ApprovalFinding[]
  message: string | null
  ownerRequired: boolean
  changes: string[] | null
}

const CAST_ITEMS = [
  { value: 'none', label: 'No conversion' },
  { value: 'DATE', label: 'Text to date' },
  { value: 'TIMESTAMP', label: 'Text to timestamp' },
]

const NO_PROBLEM: Problem = { findings: [], message: null, ownerRequired: false, changes: null }

function detailOf(error: unknown): {
  code?: string
  message?: string
  findings?: ApprovalFinding[]
} {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    return error.detail as { code?: string; message?: string; findings?: ApprovalFinding[] }
  }
  return {}
}

function initialDraft(
  approval: ApprovalBlock,
  preview: ApprovalPreview,
  declaredGrain: string | null | undefined,
): Draft {
  const saved = asContractFields(approval.contract)
  const fields = saved ??
    asContractFields(preview.contract) ?? {
      time_column: '',
      time_column_cast: '',
      required_predicates: [],
      dimensions: [],
      grains: [],
    }
  const grains =
    saved === null && fields.grains.length === 0 ? declaredTimeGrains(declaredGrain) : fields.grains
  return draftFrom({ ...fields, grains }, approval.max_age_s ?? DEFAULT_MAX_AGE_S)
}

function timeCheckFields(draft: Draft): ContractFields {
  const fields = fieldsOf(draft)
  return {
    ...fields,
    required_predicates: fields.required_predicates.filter((text) => text !== ''),
    dimensions: fields.dimensions.filter((text) => text !== ''),
  }
}

function FieldProblems({ messages }: { messages: string[] }) {
  if (messages.length === 0) return null
  return <FormGroup.Error>{messages.join(' ')}</FormGroup.Error>
}

export function ApprovalEditor({
  client,
  metric,
  approval,
  preview,
  refreshPreview,
  onApproved,
  onRevoked,
  onDirtyChange,
  toast,
}: ApprovalEditorProps) {
  const [start] = useState(() => initialDraft(approval, preview, metric.grain))
  const [draft, setDraft] = useState<Draft>(start)
  const [ack, setAck] = useState(false)
  const [predicatesDirty, setPredicatesDirty] = useState(false)
  const [dimensionsDirty, setDimensionsDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [stale, setStale] = useState(false)
  const [problem, setProblem] = useState<Problem>(NO_PROBLEM)
  const [revokeOpen, setRevokeOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [revoking, setRevoking] = useState(false)
  const [draftFindings, setDraftFindings] = useState<ApprovalFinding[] | null>(null)
  const [invalidTimeCount, setInvalidTimeCount] = useState<number | null | undefined>(undefined)

  const dirty = !sameDraft(draft, start) || predicatesDirty || dimensionsDirty
  const report = useRef(onDirtyChange)
  report.current = onDirtyChange
  useEffect(() => {
    report.current(dirty)
  }, [dirty])
  useEffect(() => () => report.current(false), [])

  const cast = draft.time_column_cast
  const timeCheckKey = JSON.stringify(timeCheckFields(draft))
  const definitionHash = preview.metric_definition_hash
  useEffect(() => {
    setInvalidTimeCount(undefined)
    setDraftFindings(null)
    let current = true
    const timer = setTimeout(() => {
      client
        .previewDraft(metric.id, JSON.parse(timeCheckKey) as ContractFields)
        .then((fresh) => {
          if (!current) return
          setDraftFindings(fresh.findings)
          if (cast) setInvalidTimeCount(fresh.invalid_time_count ?? null)
        })
        .catch(() => {
          if (current && cast) setInvalidTimeCount(null)
        })
    }, 400)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [cast, client, metric.id, timeCheckKey, definitionHash])

  const hasSaved = approval.contract != null
  const previewFields = asContractFields(preview.contract)
  const differing = hasSaved && previewFields ? differingFields(fieldsOf(draft), previewFields) : []
  const flag = (field: keyof typeof FIELD_LABELS) =>
    differing.includes(field) ? ' (differs from the current preview)' : ''

  const set = (patch: Partial<Draft>) => {
    setDraft((prev) => ({ ...prev, ...patch }))
    setProblem((prev) => ({ ...prev, findings: [], message: null }))
  }

  const hasBlankRow = [...draft.predicates, ...draft.dimensions].some((r) => r.text.trim() === '')
  const hasOwner = approval.owner != null
  const canApprove =
    ack &&
    !busy &&
    !stale &&
    hasOwner &&
    !predicatesDirty &&
    !dimensionsDirty &&
    !hasBlankRow &&
    draft.time_column.trim() !== ''

  const approve = async () => {
    setBusy(true)
    setProblem(NO_PROBLEM)
    try {
      const block = await client.approve(
        metric.id,
        contractOf(draft, contractTable(preview.contract), contractAggregate(preview.contract)),
        draft.maxAgeS,
        preview.metric_definition_hash,
      )
      setAck(false)
      toast('Approval saved.', 'success')
      onApproved(block)
    } catch (error) {
      await handleFailure(error)
    } finally {
      setBusy(false)
    }
  }

  const reload = async () => {
    setBusy(true)
    const fresh = await refreshPreview()
    setBusy(false)
    if (!fresh) return
    setStale(false)
    setProblem({
      ...NO_PROBLEM,
      message: 'The metric changed while you were reviewing it. Your edits are kept.',
      changes: previewChanges(preview, fresh),
    })
  }

  const handleFailure = async (error: unknown) => {
    const detail = detailOf(error)
    const status = error instanceof ApiError ? error.status : 0
    setAck(false)
    if (status === 409 && detail.code === 'definition_changed') {
      const fresh = await refreshPreview()
      if (!fresh) {
        setStale(true)
        setProblem({
          ...NO_PROBLEM,
          message: 'The metric changed while you were reviewing it. Your edits are kept.',
        })
        return
      }
      setProblem({
        ...NO_PROBLEM,
        message: 'The metric changed while you were reviewing it. Your edits are kept.',
        changes: previewChanges(preview, fresh),
      })
      return
    }
    if (status === 409 && detail.code === 'owner_required') {
      setProblem({ ...NO_PROBLEM, ownerRequired: true })
      return
    }
    if (status === 422) {
      setProblem({
        ...NO_PROBLEM,
        message: detail.message ?? 'The contract cannot be approved.',
        findings: detail.findings ?? [],
      })
      return
    }
    setProblem({
      ...NO_PROBLEM,
      message: error instanceof Error ? error.message : 'Saving failed.',
    })
  }

  const revoke = async () => {
    setRevoking(true)
    try {
      const block = await client.revoke(metric.id, reason.trim())
      setRevokeOpen(false)
      setReason('')
      toast('Approval revoked.', 'success')
      onRevoked(block)
    } catch (error) {
      setRevokeOpen(false)
      setProblem({
        ...NO_PROBLEM,
        message: error instanceof Error ? error.message : 'Revoking failed.',
      })
    } finally {
      setRevoking(false)
    }
  }

  const findings = problem.findings
  const previewFindings = draftFindings ?? preview.findings
  const unplaced = unplacedFindings(findings)

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {hasSaved && (
        <section className="tw:flex tw:flex-col tw:gap-2" aria-label="Saved approval">
          <h3>Saved approval</h3>
          <FactList
            facts={[
              { label: 'State', value: <StateBadge state={approval.state} /> },
              { label: 'Approved at', value: <Timestamp value={approval.approved_at} /> },
              { label: 'Approved by', value: approverLabel(approval) },
              {
                label: 'Admin override',
                value: approval.admin_override ? 'Yes, approved on the owner’s behalf' : 'No',
              },
            ]}
          />
          {approval.state === 'lapsed' && (
            <Note tone="warn">
              Lapsed means the metric definition changed since this approval. Review the proposal
              below and approve again, or revoke the old approval.
            </Note>
          )}
        </section>
      )}
      <section className="tw:flex tw:flex-col tw:gap-3" aria-label="New proposal">
        <h3>{hasSaved ? 'New proposal' : 'Proposal'}</h3>
        {!hasOwner && (
          <Note tone="warn">
            This metric has no owner. An admin must assign an owner before it can be approved.
          </Note>
        )}
        {problem.ownerRequired && (
          <Note tone="warn">An admin must assign an owner before this metric can be approved.</Note>
        )}
        {problem.message && <Alert variant="error">{problem.message}</Alert>}
        {problem.changes && (
          <Note tone="warn">
            {problem.changes.length > 0
              ? `Since you opened this, ${problem.changes.join(', ')} changed. Review the contract and the canonical SQL again, then confirm before approving.`
              : 'The metric definition changed. Review the contract and the canonical SQL again, then confirm before approving.'}
          </Note>
        )}
        {unplaced.length > 0 && (
          <Alert variant="error">{unplaced.map((f) => f.message).join(' ')}</Alert>
        )}
        {previewFindings.length > 0 && (
          <Note tone="warn">{previewFindings.map((f) => f.message).join(' ')}</Note>
        )}
        <div className="tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2">
          <div className="tw:flex tw:flex-col tw:gap-3">
            <FactList
              facts={[
                { label: 'Registered table', value: contractTable(preview.contract) },
                { label: 'Aggregate', value: <code>{contractAggregate(preview.contract)}</code> },
                { label: 'Timezone', value: 'UTC' },
              ]}
            />
            <FormGroup state={findingsFor(findings, 'time_column').length ? 'error' : undefined}>
              <Label htmlFor="ma-time-column">{`Time column${flag('time_column')}`}</Label>
              <FormGroup.Help>
                The date or timestamp column of the table that says when each row happened, for
                example order_date. Time ranges and breakdowns by day, week or month use it, in UTC.
              </FormGroup.Help>
              <TextInput
                id="ma-time-column"
                value={draft.time_column}
                disabled={busy}
                onValueChange={(value) => set({ time_column: value })}
              />
              <FieldProblems messages={findingsFor(findings, 'time_column')} />
            </FormGroup>
            <FormGroup>
              <Label>Convert text to date</Label>
              <Select
                aria-label="Convert text to date"
                items={CAST_ITEMS}
                value={draft.time_column_cast || 'none'}
                disabled={busy}
                onValueChange={(value) =>
                  set({
                    time_column_cast: value === 'none' ? '' : (value as Draft['time_column_cast']),
                  })
                }
              />
              <FormGroup.Help>
                Needed when the time column is stored as text. Values that cannot be converted are
                left out of the numbers and keep them from being verified.
              </FormGroup.Help>
              {cast && invalidTimeCount !== undefined && (
                <div role="status">
                  <Note tone={invalidTimeCount ? 'warn' : 'neutral'}>
                    {invalidTimeCount === null
                      ? 'The unconvertible values could not be counted.'
                      : `Values that cannot be converted: ${invalidTimeCount}`}
                  </Note>
                </div>
              )}
            </FormGroup>
            <FormGroup>
              <Label>{`Grains${flag('grains')}`}</Label>
              <Segmented
                type="multiple"
                size="small"
                aria-label="Grains"
                value={draft.grains}
                disabled={busy}
                onValueChange={(next) => set({ grains: GRAINS.filter((g) => next.includes(g)) })}
              >
                {GRAINS.map((grain) => (
                  <Segmented.Item key={grain} value={grain}>
                    {grain}
                  </Segmented.Item>
                ))}
              </Segmented>
              <FormGroup.Help>
                {draft.grains.length > 0
                  ? `Selected: ${draft.grains.join(', ')}. Readers can break this number down by these time periods.`
                  : 'None selected: no time breakdown is approved.'}
              </FormGroup.Help>
              <FieldProblems messages={findingsFor(findings, 'grains')} />
            </FormGroup>
            <FormGroup>
              <Label>{`Required predicates${flag('required_predicates')}`}</Label>
              <FormGroup.Help>
                Mandatory filters that apply to every number computed from this metric, for example
                status = 'active'. Several predicates are combined with AND. They were prefilled
                from the metric’s filters: compare them with the canonical SQL.
              </FormGroup.Help>
              <ListEditor
                label="Required predicates"
                noun="predicate"
                placeholder="status = 'active'"
                rows={draft.predicates}
                onChange={(rows) => set({ predicates: rows })}
                dirty={predicatesDirty}
                onDirtyChange={setPredicatesDirty}
                pending={busy}
              />
              <FieldProblems messages={findingsFor(findings, 'required_predicates')} />
            </FormGroup>
            <FormGroup>
              <Label>{`Dimensions${flag('dimensions')}`}</Label>
              <FormGroup.Help>
                Columns readers may break this number down by, for example country. With no
                dimensions, no breakdowns are approved.
              </FormGroup.Help>
              <ListEditor
                label="Dimensions"
                noun="dimension"
                placeholder="country"
                rows={draft.dimensions}
                onChange={(rows) => set({ dimensions: rows })}
                dirty={dimensionsDirty}
                onDirtyChange={setDimensionsDirty}
                pending={busy}
              />
              <FieldProblems messages={findingsFor(findings, 'dimensions')} />
            </FormGroup>
            <FormGroup>
              <Label>Maximum age of a number</Label>
              <FormGroup.Help>
                How old a computed number may be before it stops counting as verified. A shorter age
                is stricter. The default is 24 hours.
              </FormGroup.Help>
              <Select
                aria-label="Maximum age of a number"
                items={ageItems(draft.maxAgeS)}
                value={String(draft.maxAgeS)}
                disabled={busy}
                onValueChange={(value) => set({ maxAgeS: Number(value) })}
              />
            </FormGroup>
          </div>
          <div className="tw:flex tw:flex-col tw:gap-2">
            <h4>Canonical SQL</h4>
            <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
              {preview.canonical_sql ?? 'The metric has no canonical SQL.'}
            </pre>
          </div>
        </div>
        <Note tone="neutral">
          The approval certifies this contract’s calculation, not arbitrary SQL and not the quality
          of the data.
        </Note>
        <FormGroup.Help>
          Before you confirm: check that every required predicate matches a condition in the
          canonical SQL on the right, and that nothing the SQL filters on is missing from the list.
        </FormGroup.Help>
        <div className="tw:flex tw:items-center tw:gap-2">
          <Checkbox
            id="ma-ack"
            checked={ack}
            disabled={busy}
            onCheckedChange={(checked) => setAck(checked === true)}
          />
          <label htmlFor="ma-ack">I compared the required predicates with the canonical SQL</label>
        </div>
        {stale && (
          <Note tone="warn" action={{ label: 'Reload', onClick: () => void reload() }}>
            The metric changed and reloading it failed. Reload before approving.
          </Note>
        )}
        {(predicatesDirty || dimensionsDirty) && (
          <Note tone="warn">Apply your row edits before approving.</Note>
        )}
        {hasBlankRow && <Note tone="warn">Fill in or remove the empty row before approving.</Note>}
        <div className="tw:flex tw:gap-2">
          <Button
            type="button"
            disabled={busy}
            disabledReason={
              canApprove || busy
                ? undefined
                : stale
                  ? 'This metric changed meanwhile. Reload to see the latest.'
                  : !hasOwner
                    ? 'Assign an owner first.'
                    : predicatesDirty || dimensionsDirty
                      ? 'Apply or discard your edits first.'
                      : hasBlankRow
                        ? 'Fill in or remove the empty row.'
                        : draft.time_column.trim() === ''
                          ? 'Pick the time column.'
                          : 'Confirm you reviewed the metric.'
            }
            isLoading={busy}
            onClick={() => void approve()}
          >
            Approve
          </Button>
          {hasSaved && (
            <Button
              type="button"
              variant="danger"
              disabled={busy}
              onClick={() => setRevokeOpen(true)}
            >
              Revoke approval
            </Button>
          )}
        </div>
      </section>
      <ConfirmAction
        open={revokeOpen}
        title="Revoke approval"
        body="This revokes all active approvals of this metric. Numbers computed from it stop being verified."
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={revoking}
        confirmDisabled={reason.trim() === ''}
        onCancel={() => setRevokeOpen(false)}
        onConfirm={() => void revoke()}
      >
        <FormGroup>
          <Label htmlFor="ma-revoke-reason">Reason</Label>
          <TextInput
            id="ma-revoke-reason"
            value={reason}
            maxLength={500}
            onValueChange={setReason}
          />
        </FormGroup>
      </ConfirmAction>
    </div>
  )
}
