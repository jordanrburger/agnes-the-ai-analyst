import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Button } from '@keboola/design'
import { AppLink, ReadMore, StateView } from '../../patterns'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { CompactPanelApi } from './api'
import { AsksBeforeField } from './AsksBeforeField'
import { BoundInstructions } from './BoundInstructions'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'
import { TextSettingField } from './TextSettingField'
import { settingsKey, useSettingsSave } from './useSettingsSave'

export function AboutCard({ agent, api }: { agent: AgentIndexRow; api: CompactPanelApi }) {
  const canEdit = !isRecipient(agent) && agent.editable && !agent.is_default
  const [revision, setRevision] = useState(0)
  const settings = useQuery({
    queryKey: settingsKey(agent.id),
    queryFn: () => api.settings(agent.id),
    retry: false,
  })
  const save = useSettingsSave(api, agent.id, () => setRevision((n) => n + 1))
  const current = settings.data
  if (settings.isError)
    return (
      <PanelCard card="about" title="About">
        <CardFailed
          message="The agent's details could not be loaded."
          onRetry={() => void settings.refetch()}
        />
      </PanelCard>
    )
  if (!current)
    return settings.isPending && canEdit ? (
      <PanelCard card="about" title="About">
        <StateView state="loading" message="Loading details…" />
      </PanelCard>
    ) : null
  if (!canEdit && !current.role && !current.instructions && !current.asksBefore) return null
  return (
    <PanelCard card="about" title="About">
      <div className="agent-panel-compact__fields" key={revision}>
        {canEdit ? (
          <>
            <TextSettingField
              id="agent-panel-name"
              label="Name"
              value={current.name}
              placeholder="Name the agent"
              required="Give the agent a name, or press Escape to keep the old one."
              onSave={(name) => save('name', { ...current, name })}
            />
            <TextSettingField
              id="agent-panel-role"
              label="What I do"
              value={current.role}
              placeholder="One line on what this agent is for"
              lines={{ min: 2, max: 6 }}
              onSave={(role) => save('role', { ...current, role })}
            />
            {current.boundPath ? (
              <BoundInstructions instructions={current.instructions} path={current.boundPath} />
            ) : (
              <TextSettingField
                id="agent-panel-instructions"
                label="Instructions"
                value={current.instructions}
                placeholder="What this agent does and how"
                lines={{ min: 4, max: 14 }}
                onSave={(instructions) => save('instructions', { ...current, instructions })}
              />
            )}
          </>
        ) : (
          <>
            {current.role ? <p className="agent-panel-about__lead">{current.role}</p> : null}
            {current.instructions ? (
              <ReadMore lines={4}>
                <span className="agent-panel-about__instructions">{current.instructions}</span>
              </ReadMore>
            ) : null}
          </>
        )}
        {current.asksBefore ? (
          <AsksBeforeField
            value={current.asksBefore}
            onSave={(asksBefore) => save('asksBefore', { ...current, asksBefore })}
          />
        ) : null}
        {canEdit ? (
          <div>
            <Button variant="secondary" size="small" asChild>
              <AppLink href={builderHref(agent)}>Edit agent</AppLink>
            </Button>
          </div>
        ) : null}
      </div>
    </PanelCard>
  )
}
