import { Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { readBootstrap } from '../../bootstrap'
import { SettingRow } from '../../patterns/SettingRow'
import type { AgentAdminTools, CompactPanelApi } from './api'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'

export const ADMIN_TOOLS_LABEL = 'Admin tools'
export const ADMIN_TOOLS_HELP =
  'Lets this agent read and change what needs admin rights, with your admin rights, in your conversations with it. Some changes ask you on a card first. Nobody else who talks to it gets them.'

export const adminToolsSaved = (enabled: boolean) =>
  enabled
    ? 'Admin tools are on. The agent has them from your next message.'
    : 'Admin tools are off. The agent no longer has them from your next message.'

const notForYou = (error: unknown) =>
  error instanceof ApiError && [403, 404, 501].includes(error.status)

const viewerIsAdmin = (): boolean => {
  try {
    return readBootstrap().user.is_admin
  } catch {
    return false
  }
}

function useAdminTools(api: CompactPanelApi, agentId: string) {
  const queryClient = useQueryClient()
  const key = ['agent-panel-admin-tools', agentId] as const
  const current = useQuery({
    queryKey: key,
    queryFn: () => api.adminTools(agentId),
    enabled: viewerIsAdmin(),
    retry: false,
  })
  const save = useMutation({
    mutationFn: (enabled: boolean) => api.setAdminTools(agentId, enabled),
    onSuccess: (saved) => queryClient.setQueryData(key, saved),
    meta: { success: (saved: unknown) => adminToolsSaved((saved as AgentAdminTools).enabled) },
  })
  return { current, save, failed: current.isError && !notForYou(current.error) }
}

function AdminToolsSetting({
  admin,
  label,
  busy,
  onChange,
}: {
  admin: AgentAdminTools
  label: string
  busy: boolean
  onChange: (enabled: boolean) => void
}) {
  return (
    <SettingRow
      label={label}
      description={admin.available ? ADMIN_TOOLS_HELP : admin.reason}
      disabled={!admin.available || busy}
      control={({ controlId, descriptionId }) => (
        <Switch
          id={controlId}
          aria-describedby={descriptionId}
          checked={admin.enabled}
          disabled={!admin.available || busy}
          onCheckedChange={(next) => onChange(next === true)}
        />
      )}
    />
  )
}

export function AdminToolsRow({ api, agentId }: { api: CompactPanelApi; agentId: string }) {
  const { current, save, failed } = useAdminTools(api, agentId)
  if (failed)
    return (
      <CardFailed
        message="Admin tools could not be loaded."
        onRetry={() => void current.refetch()}
      />
    )
  if (!current.data) return null
  return (
    <AdminToolsSetting
      admin={current.data}
      label={ADMIN_TOOLS_LABEL}
      busy={save.isPending}
      onChange={(enabled) => save.mutate(enabled)}
    />
  )
}

export function AdminToolsCard({ api, agentId }: { api: CompactPanelApi; agentId: string }) {
  const { current, save, failed } = useAdminTools(api, agentId)
  if (failed)
    return (
      <PanelCard card="admin" title={ADMIN_TOOLS_LABEL}>
        <CardFailed
          message="Admin tools could not be loaded."
          onRetry={() => void current.refetch()}
        />
      </PanelCard>
    )
  const admin = current.data
  if (!admin) return null
  return (
    <PanelCard card="admin" title={ADMIN_TOOLS_LABEL} summary={admin.enabled ? 'On' : 'Off'}>
      <AdminToolsSetting
        admin={admin}
        label={admin.available ? 'Use admin tools' : 'Not available for this agent'}
        busy={save.isPending}
        onChange={(enabled) => save.mutate(enabled)}
      />
    </PanelCard>
  )
}
