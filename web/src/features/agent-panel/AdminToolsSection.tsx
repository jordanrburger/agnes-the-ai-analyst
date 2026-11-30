import { Switch } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { SidePanelSection } from '../../patterns'
import { SettingRow } from '../../patterns/SettingRow'
import { panelKeys, type AgentPanel, type AgentPanelApi } from './api'

export const ADMIN_TOOLS_LABEL = 'Admin tools'
export const ADMIN_TOOLS_HELP =
  'Lets this agent read and change what needs admin rights, with your admin rights, in your conversations with it. Some changes ask you on a card first. Nobody else who talks to it gets them.'

export const adminToolsSaved = (enabled: boolean) =>
  enabled
    ? 'Admin tools are on. The agent has them from your next message.'
    : 'Admin tools are off. The agent no longer has them from your next message.'

export function AdminToolsSection({ api, panel }: { api: AgentPanelApi; panel: AgentPanel }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (enabled: boolean) => api.setAdminTools(panel.agent_id, enabled),
    onSuccess: (saved) =>
      queryClient.setQueryData<AgentPanel>(panelKeys.one(panel.agent_id), (now) =>
        now?.admin_tools
          ? { ...now, admin_tools: { ...now.admin_tools, enabled: saved.enabled } }
          : now,
      ),
    meta: { success: (saved: unknown) => adminToolsSaved((saved as { enabled: boolean }).enabled) },
  })
  const admin = panel.admin_tools
  if (!admin) return null
  return (
    <SidePanelSection title="Admin">
      <SettingRow
        label={ADMIN_TOOLS_LABEL}
        description={admin.available ? ADMIN_TOOLS_HELP : admin.reason}
        disabled={!admin.available || save.isPending}
        control={({ controlId, descriptionId }) => (
          <Switch
            id={controlId}
            aria-describedby={descriptionId}
            checked={admin.enabled}
            disabled={!admin.available || save.isPending}
            onCheckedChange={(next) => save.mutate(next === true)}
          />
        )}
      />
    </SidePanelSection>
  )
}
