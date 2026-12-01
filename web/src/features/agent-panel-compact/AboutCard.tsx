import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { ButtonInline } from '@keboola/design'
import { AppLink, ReadMore, StateView } from '../../patterns'
import { builderRetired, isRecipient, settingsHref, type AgentIndexRow } from '../agents-list/model'
import type { CompactPanelApi } from './api'
import { AsksBeforeField } from './AsksBeforeField'
import { BoundInstructions } from './BoundInstructions'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'
import { EditableText, PanelField } from './PanelField'
import { settingsKey, useSettingsSave } from './useSettingsSave'

export function AboutCard({
  agent,
  api,
  onEditingChange,
  responsibilities,
}: {
  agent: AgentIndexRow
  api: CompactPanelApi
  onEditingChange?: (editing: boolean) => void
  responsibilities?: ReactNode
}) {
  const retired = builderRetired()
  const canEdit = !isRecipient(agent) && agent.editable && !agent.is_default
  const [revision, setRevision] = useState(0)
  const queryClient = useQueryClient()
  const settings = useQuery({
    queryKey: settingsKey(agent.id),
    queryFn: () => api.settings(agent.id, queryClient),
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
            {builderRetired() ? (
              <EditableText
                id="agent-panel-name"
                label="Name"
                value={current.name}
                placeholder="Name this agent"
                lines={{ min: 1, max: 2 }}
                tone="body"
                singleLine
                onEditingChange={onEditingChange}
                onSave={(name) => save('name', { ...current, name })}
              />
            ) : null}
            <EditableText
              id="agent-panel-role"
              label={retired ? 'What it’s for' : 'What I do'}
              value={current.role}
              placeholder="Add one line on what this agent is for"
              lines={{ min: 1, max: 6 }}
              tone="lead"
              onEditingChange={onEditingChange}
              onSave={(role) => save('role', { ...current, role })}
            />
            {responsibilities}
            {current.boundPath ? (
              <BoundInstructions instructions={current.instructions} path={current.boundPath} />
            ) : (
              <EditableText
                id="agent-panel-instructions"
                label="Instructions"
                value={current.instructions}
                placeholder="Add what this agent does and how"
                lines={{ min: 1, max: 14 }}
                tone="body"
                onEditingChange={onEditingChange}
                onSave={(instructions) => save('instructions', { ...current, instructions })}
              />
            )}
          </>
        ) : (
          <>
            {current.role ? (
              <PanelField label={retired ? 'What it’s for' : 'What I do'}>
                <p className="agent-panel-field__text" data-tone="lead">
                  {current.role}
                </p>
              </PanelField>
            ) : null}
            {responsibilities}
            {current.instructions ? (
              <PanelField label="Instructions">
                <ReadMore lines={6}>
                  <p className="agent-panel-field__text" data-tone="body">
                    {current.instructions}
                  </p>
                </ReadMore>
              </PanelField>
            ) : null}
          </>
        )}
        {current.asksBefore ? (
          <AsksBeforeField
            value={current.asksBefore}
            onSave={(asksBefore) => save('asksBefore', { ...current, asksBefore })}
          />
        ) : null}
        {canEdit && !retired ? (
          <div>
            <ButtonInline color="link" asChild>
              <AppLink href={settingsHref(agent)}>Edit agent</AppLink>
            </ButtonInline>
          </div>
        ) : null}
      </div>
    </PanelCard>
  )
}
