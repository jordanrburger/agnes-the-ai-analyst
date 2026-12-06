import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Note, ReadMore, StateView } from '../../patterns'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { CompactPanelApi } from './api'
import { AsksBeforeField } from './AsksBeforeField'
import { BoundInstructions } from './BoundInstructions'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'
import { EditableText, PanelField } from './PanelField'
import { settingsKey, useSettingsSave } from './useSettingsSave'
import { fetchWorkflowsUsing, workflowsUsingKey, workflowsUsingNotes } from './workflowsUsing'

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
  const canEdit = !isRecipient(agent) && agent.editable && !agent.is_default
  const [revision, setRevision] = useState(0)
  const queryClient = useQueryClient()
  const settings = useQuery({
    queryKey: settingsKey(agent.id),
    queryFn: () => api.settings(agent.id, queryClient),
    retry: false,
  })
  const save = useSettingsSave(api, agent.id, () => setRevision((n) => n + 1))
  const using = useQuery({
    queryKey: workflowsUsingKey(agent.id),
    queryFn: () => fetchWorkflowsUsing(api, queryClient, agent.id),
    enabled: canEdit,
    retry: false,
  })
  const usingNotes = using.data ? workflowsUsingNotes(using.data) : []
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
      {canEdit && using.isError ? (
        <Note
          tone="neutral"
          icon="danger"
          heading="Couldn’t check which workflows use this agent"
          actions={[{ label: 'Try again', onClick: () => void using.refetch() }]}
        >
          Editing it may stop a workflow that does.
        </Note>
      ) : null}
      {canEdit
        ? usingNotes.map((note) => (
            <Note
              key={note.id}
              id={`agent-workflows-${note.id}`}
              tone={note.tone}
              heading={note.heading}
              actions={note.actions}
            >
              {note.body}
            </Note>
          ))
        : null}
      <div className="agent-panel-compact__fields" key={revision}>
        {canEdit ? (
          <>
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
            <EditableText
              id="agent-panel-role"
              label="What it’s for"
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
              <PanelField label="What it’s for">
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
      </div>
    </PanelCard>
  )
}
