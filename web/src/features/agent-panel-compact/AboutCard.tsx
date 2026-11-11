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
import { EditableText } from './EditableText'
import { settingsKey, useSettingsSave } from './useSettingsSave'

export function AboutCard({
  agent,
  api,
  onEditingChange,
}: {
  agent: AgentIndexRow
  api: CompactPanelApi
  onEditingChange?: (editing: boolean) => void
}) {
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
            <EditableText
              id="agent-panel-role"
              label="What I do"
              value={current.role}
              placeholder="Add one line on what this agent is for"
              lines={{ min: 2, max: 6 }}
              tone="lead"
              onEditingChange={onEditingChange}
              onSave={(role) => save('role', { ...current, role })}
            />
            {current.boundPath ? (
              <BoundInstructions instructions={current.instructions} path={current.boundPath} />
            ) : (
              <EditableText
                id="agent-panel-instructions"
                label="Instructions"
                value={current.instructions}
                placeholder="Add what this agent does and how"
                lines={{ min: 4, max: 14 }}
                tone="body"
                onEditingChange={onEditingChange}
                onSave={(instructions) => save('instructions', { ...current, instructions })}
              />
            )}
          </>
        ) : (
          <>
            {current.role ? (
              <div className="agent-panel-field">
                <span className="agent-panel-field__label">What I do</span>
                <p className="agent-panel-field__text" data-tone="lead">
                  {current.role}
                </p>
              </div>
            ) : null}
            {current.instructions ? (
              <div className="agent-panel-field">
                <span className="agent-panel-field__label">Instructions</span>
                <ReadMore lines={6}>
                  <p className="agent-panel-field__text" data-tone="body">
                    {current.instructions}
                  </p>
                </ReadMore>
              </div>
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
