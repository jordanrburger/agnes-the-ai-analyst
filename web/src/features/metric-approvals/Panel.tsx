import { Alert } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Note } from '../../patterns'
import type { metricApprovalsApi } from './api'
import { ApprovalEditor } from './ApprovalEditor'
import { OwnerAdmin } from './OwnerAdmin'
import { SavedApproval } from './SavedApproval'
import type { ApprovalBlock } from './types'

type Client = ReturnType<typeof metricApprovalsApi>

export const QUERY_BASE = ['metric-approvals'] as const

export interface PanelProps {
  client: Client
  metricId: string
  onDirtyChange: (dirty: boolean) => void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function PanelBody({ client, metricId, onDirtyChange, toast }: PanelProps) {
  const queryClient = useQueryClient()
  const rowQuery = useQuery({
    queryKey: [...QUERY_BASE, 'row', metricId],
    queryFn: () => client.one(metricId),
    staleTime: 0,
  })
  const row = rowQuery.data
  const canManage = row?.capabilities.can_manage === true
  const previewQuery = useQuery({
    queryKey: [...QUERY_BASE, 'preview', metricId],
    queryFn: () => client.preview(metricId),
    enabled: canManage,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  const refreshRow = () =>
    queryClient.invalidateQueries({ queryKey: QUERY_BASE, refetchType: 'active' })

  const accept = (block: ApprovalBlock) => {
    queryClient.setQueryData(
      [...QUERY_BASE, 'row', metricId],
      row ? { ...row, approval: block } : row,
    )
    void refreshRow()
  }

  if (rowQuery.isPending) return <p>Loading…</p>
  if (rowQuery.isError) {
    return <Alert variant="error">{`Failed to load: ${rowQuery.error.message}`}</Alert>
  }
  if (!row) {
    return <Note tone="neutral">This metric does not exist or you cannot read its table.</Note>
  }

  const owner = row.capabilities.can_assign_owner ? (
    <OwnerAdmin client={client} row={row} onChanged={refreshRow} toast={toast} />
  ) : null

  if (!canManage) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <SavedApproval row={row} />
        {owner}
      </div>
    )
  }

  let editor
  if (previewQuery.isPending) editor = <p>Loading…</p>
  else if (previewQuery.isError) {
    editor = (
      <Alert variant="error">{`Failed to load the proposal: ${previewQuery.error.message}`}</Alert>
    )
  } else {
    editor = (
      <ApprovalEditor
        key={`${metricId}:${row.approval.approval_id ?? 'none'}`}
        client={client}
        row={row}
        preview={previewQuery.data}
        refreshPreview={async () => (await previewQuery.refetch()).data}
        onApproved={accept}
        onRevoked={accept}
        onDirtyChange={onDirtyChange}
        toast={toast}
      />
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {owner}
      {editor}
    </div>
  )
}
