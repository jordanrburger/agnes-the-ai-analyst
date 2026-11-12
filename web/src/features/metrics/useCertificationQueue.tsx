import { AppLink } from '../../patterns/AppLink'
import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import {
  ConfirmAction,
  CopyValue,
  FactList,
  SidePanel,
  Timestamp,
  type Column,
} from '../../patterns'
import type { ApiClient } from '../../api/client'
import {
  certificationApi,
  type CertificationRequestRow,
  type ResolutionKind,
} from './certificationApi'
import { humanError } from '../../api/errorMessages'
const KINDS: { value: ResolutionKind; label: string; ref?: string }[] = [
  { value: 'approved_metric', label: 'A metric was approved', ref: 'Metric id' },
  {
    value: 'certified_query',
    label: 'A certified query answers it',
    ref: 'Certified query id or slug',
  },
  { value: 'duplicate', label: 'Duplicate of another request', ref: 'Request id' },
  { value: 'declined', label: 'Declined' },
]

function target(row: CertificationRequestRow): string {
  return row.metric_id ?? row.certified_query_id ?? 'New metric'
}

const SHORT_ID_LENGTH = 11

export function shortRequestId(id: string): string {
  return id.slice(0, SHORT_ID_LENGTH)
}

const COLUMNS: Column<CertificationRequestRow>[] = [
  { id: 'id', header: 'Id', cell: (row) => <code title={row.id}>{shortRequestId(row.id)}</code> },
  { id: 'question', header: 'Request', cell: (row) => row.question },
  { id: 'target', header: 'For', cell: (row) => target(row) },
  { id: 'votes', header: 'Votes', cell: (row) => String(row.votes) },
  { id: 'seen', header: 'Reported in', cell: (row) => String(row.occurrence_count) },
  {
    id: 'artifact',
    header: 'Artifact',
    cell: (row) => {
      const first = row.occurrences[0]
      if (!first) return ''
      return (
        <AppLink
          href={`/artifacts/${encodeURIComponent(first.artifact_id)}`}
          onClick={(event) => event.stopPropagation()}
        >
          {first.artifact_id}
        </AppLink>
      )
    },
  },
  { id: 'requester', header: 'Requested by', cell: (row) => row.requester_email ?? '' },
  { id: 'filed', header: 'Filed', cell: (row) => <Timestamp value={row.created_at} /> },
]

export interface CertificationQueue {
  query: {
    data?: CertificationRequestRow[]
    isPending: boolean
    isError: boolean
    error: Error | null
  }
  columns: Column<CertificationRequestRow>[]
  rowActions: (row: CertificationRequestRow) => ReactNode
  onRowActivate: (row: CertificationRequestRow) => void
  dialog: ReactNode
}

export function useCertificationQueue(
  api: ApiClient,
  enabled: boolean,
  toast: (message: string, kind?: 'success' | 'error') => void,
): CertificationQueue {
  const client = useMemo(() => certificationApi(api), [api])
  const queryClient = useQueryClient()
  const list = useQuery({
    queryKey: ['certification-requests', 'queue'],
    queryFn: () => client.list(),
    enabled,
  })
  const [resolving, setResolving] = useState<CertificationRequestRow | null>(null)
  const [kind, setKind] = useState<ResolutionKind>('approved_metric')
  const [ref, setRef] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [inspectedId, setInspectedId] = useState<string | null>(null)
  const inspected = list.data?.find((row) => row.id === inspectedId) ?? null
  const duplicateTargets = (list.data ?? []).filter((row) => row.id !== resolving?.id)
  const spec = KINDS.find((item) => item.value === kind)

  const close = () => {
    setResolving(null)
    setKind('approved_metric')
    setRef('')
    setNote('')
  }

  const submit = async () => {
    if (!resolving) return
    setBusy(true)
    try {
      await client.resolve(resolving.id, { kind, ref: ref.trim(), note: note.trim() })
      toast('Request resolved.', 'success')
      close()
      await queryClient.invalidateQueries({ queryKey: ['certification-requests'] })
    } catch (error) {
      toast(error instanceof Error ? humanError(error) : 'Resolving failed.', 'error')
    } finally {
      setBusy(false)
    }
  }

  const dialog = (
    <ConfirmAction
      open={resolving !== null}
      title="Resolve certification request"
      body={resolving?.question}
      tone="primary"
      confirmLabel="Resolve"
      busyLabel="Resolving…"
      busy={busy}
      confirmDisabled={spec?.ref !== undefined && ref.trim() === ''}
      onCancel={close}
      onConfirm={() => void submit()}
    >
      <FormGroup>
        <Label htmlFor="cr-kind">Outcome</Label>
        <Select
          id="cr-kind"
          items={KINDS.map(({ value, label }) => ({ value, label }))}
          value={kind}
          onValueChange={(value) => setKind(String(value) as ResolutionKind)}
        />
      </FormGroup>
      {kind === 'duplicate' && (
        <FormGroup>
          <Label htmlFor="cr-pick">Pick the request it duplicates</Label>
          <Select
            id="cr-pick"
            items={duplicateTargets.map((row) => ({
              value: row.id,
              label: `${row.id} — ${row.question}`.slice(0, 120),
            }))}
            value={duplicateTargets.some((row) => row.id === ref) ? ref : ''}
            onValueChange={(value) => setRef(String(value))}
          />
        </FormGroup>
      )}
      {spec?.ref && (
        <FormGroup>
          <Label htmlFor="cr-ref">{spec.ref}</Label>
          <TextInput id="cr-ref" value={ref} onValueChange={setRef} disabled={busy} />
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor="cr-note">Note (optional)</Label>
        <Textarea
          id="cr-note"
          value={note}
          onValueChange={setNote}
          maxLength={2000}
          disabled={busy}
        />
      </FormGroup>
    </ConfirmAction>
  )

  const panel = (
    <SidePanel
      open={inspected !== null}
      onOpenChange={(open) => !open && setInspectedId(null)}
      title="Certification request"
      subtitle={inspected?.id}
    >
      {inspected && (
        <div className="tw:flex tw:flex-col tw:gap-4">
          <FactList
            facts={[
              {
                label: 'Request id',
                value: <CopyValue label="Request id" value={inspected.id} />,
              },
              {
                label: 'Target',
                value: inspected.metric_id
                  ? `Metric ${inspected.metric_id}`
                  : inspected.certified_query_id
                    ? `Certified query ${inspected.certified_query_id}`
                    : 'New metric',
              },
              { label: 'Question', value: inspected.question },
              {
                label: 'Proposed metric description',
                value: inspected.proposed_metric_description ?? '',
              },
              { label: 'Expected value', value: inspected.example_expected_value ?? '' },
              { label: 'Votes', value: String(inspected.votes) },
              { label: 'Requested by', value: inspected.requester_email ?? '' },
              { label: 'Filed', value: <Timestamp value={inspected.created_at} /> },
            ]}
          />
          <h3 className="tw:text-sm tw:font-semibold">Reported in</h3>
          {inspected.occurrences.length === 0 ? (
            <p>No artifact reported this request.</p>
          ) : (
            <ul className="tw:flex tw:flex-col tw:gap-1">
              {inspected.occurrences.map((occurrence) => (
                <li key={occurrence.id}>
                  <AppLink href={`/artifacts/${encodeURIComponent(occurrence.artifact_id)}`}>
                    {occurrence.artifact_id}
                  </AppLink>
                  {occurrence.query_name ? ` · ${occurrence.query_name}` : ''}
                  {occurrence.version_number ? ` · v${occurrence.version_number}` : ''}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </SidePanel>
  )

  return {
    query: {
      data: list.data,
      isPending: list.isPending,
      isError: list.isError,
      error: list.error,
    },
    columns: COLUMNS,
    rowActions: (row) => (
      <Button type="button" size="small" onClick={() => setResolving(row)}>
        Resolve
      </Button>
    ),
    onRowActivate: (row) => setInspectedId(row.id),
    dialog: (
      <>
        {panel}
        {dialog}
      </>
    ),
  }
}
