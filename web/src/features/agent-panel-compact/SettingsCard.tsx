import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@keboola/design'
import { AppLink, ReadMore } from '../../patterns'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { CompactPanelApi } from './api'
import { InstructionsField } from './InstructionsField'
import { PanelCard } from './PanelCard'
import { TokenCapField } from './TokenCapField'
import { settingsKey, useSettingsSave } from './useSettingsSave'

export function SettingsCard({ agent, api }: { agent: AgentIndexRow; api: CompactPanelApi }) {
  const canEdit = !isRecipient(agent) && agent.editable && !agent.is_default
  const [revision, setRevision] = useState(0)
  const settings = useQuery({
    queryKey: settingsKey(agent.id),
    queryFn: () => api.settings(agent.id),
    retry: false,
  })
  const save = useSettingsSave(api, agent.id, () => setRevision((n) => n + 1))
  const current = settings.data
  if (!current || (!canEdit && !current.instructions)) return null
  return (
    <PanelCard card="settings" title="Settings">
      {canEdit ? (
        <div className="agent-panel-compact__fields" key={revision}>
          <InstructionsField
            instructions={current.instructions}
            onSave={(instructions) => save('instructions', { ...current, instructions })}
          />
          <TokenCapField
            cap={current.tokenCap}
            disabled={false}
            onSave={(tokenCap) => save('tokenCap', { ...current, tokenCap })}
          />
          <div>
            <Button variant="secondary" size="small" asChild>
              <AppLink href={builderHref(agent)}>Edit agent</AppLink>
            </Button>
          </div>
        </div>
      ) : (
        <ReadMore lines={4}>
          <span className="agent-panel-about__instructions">{current.instructions}</span>
        </ReadMore>
      )}
    </PanelCard>
  )
}
