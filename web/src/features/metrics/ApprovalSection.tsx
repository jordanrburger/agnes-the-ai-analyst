import { Alert } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Note, StateView } from '../../patterns'
import type { ApiClient } from '../../api/client'
import type { metricsApi } from './api'
import { ApprovalEditor } from './ApprovalEditor'
import { OwnerAdmin } from './OwnerAdmin'
import { RefreshPolicy } from './RefreshPolicy'
import { SavedApproval } from './SavedApproval'
import type { ApprovalBlock, Capabilities, EditorMetric } from './types'
import { humanError } from '../../api/errorMessages'

type Client = ReturnType<typeof metricsApi>

export const QUERY_BASE = ['metrics'] as const

export interface ApprovalSectionProps {
  api: ApiClient
  client: Client
  metric: EditorMetric
  approval: ApprovalBlock
  capabilities: Capabilities
  onDirtyChange: (dirty: boolean) => void
  toast: (message: string, kind?: 'success' | 'error') => void
}

export function ApprovalSection({
  api,
  client,
  metric,
  approval,
  capabilities,
  onDirtyChange,
  toast,
}: ApprovalSectionProps) {
  const queryClient = useQueryClient()
  const available = approval.state !== 'unavailable'
  const canManage = available && capabilities.can_manage
  const previewQuery = useQuery({
    queryKey: [...QUERY_BASE, 'preview', metric.id],
    queryFn: () => client.preview(metric.id),
    enabled: canManage,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: QUERY_BASE })

  if (!available) {
    return (
      <Note tone="neutral">
        Approvals are not available on this instance: they need the Postgres app-state backend.
      </Note>
    )
  }

  const owner = capabilities.can_assign_owner ? (
    <OwnerAdmin
      api={api}
      client={client}
      metricId={metric.id}
      approval={approval}
      onChanged={refresh}
      toast={toast}
    />
  ) : null

  const policy = (
    <RefreshPolicy
      client={client}
      metricId={metric.id}
      approval={approval}
      canManage={canManage}
      onChanged={refresh}
      toast={toast}
    />
  )

  if (!canManage) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <SavedApproval approval={approval} />
        {policy}
        {owner}
      </div>
    )
  }

  let editor
  if (previewQuery.data === undefined) {
    editor = previewQuery.isError ? (
      <Alert variant="error">{`Failed to load the proposal: ${humanError(previewQuery.error)}`}</Alert>
    ) : (
      <StateView state="loading" message="Loading the proposal…" />
    )
  } else {
    editor = (
      <ApprovalEditor
        key={`${metric.id}:${approval.approval_id ?? 'none'}`}
        client={client}
        metric={metric}
        approval={approval}
        preview={previewQuery.data}
        refreshPreview={async () => {
          const result = await previewQuery.refetch()
          return result.isError ? undefined : result.data
        }}
        onApproved={() => void refresh()}
        onRevoked={() => void refresh()}
        onDirtyChange={onDirtyChange}
        toast={toast}
      />
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {owner}
      {editor}
      {policy}
    </div>
  )
}
