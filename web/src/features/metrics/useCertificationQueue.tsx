import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { ConfirmAction, type Column } from '../../patterns'
import type { ApiClient } from '../../api/client'
import {
  certificationApi,
  type CertificationRequestRow,
  type ResolutionKind,
} from './certificationApi'
import { fmtTime } from './state'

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

const COLUMNS: Column<CertificationRequestRow>[] = [
  { id: 'question', header: 'Request', cell: (row) => row.question },
  { id: 'target', header: 'For', cell: (row) => target(row) },
  { id: 'votes', header: 'Votes', cell: (row) => String(row.votes) },
  { id: 'seen', header: 'Reported in', cell: (row) => String(row.occurrence_count) },
  { id: 'requester', header: 'Requested by', cell: (row) => row.requester_email ?? '' },
  { id: 'filed', header: 'Filed', cell: (row) => fmtTime(row.created_at) },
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
      toast(error instanceof Error ? error.message : 'Resolving failed.', 'error')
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
          sizing="medium"
          items={KINDS.map(({ value, label }) => ({ value, label }))}
          value={kind}
          onValueChange={(value) => setKind(String(value) as ResolutionKind)}
        />
      </FormGroup>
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
    dialog,
  }
}
