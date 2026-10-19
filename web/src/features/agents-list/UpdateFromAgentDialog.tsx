import { FormGroup, Label, Select } from '@keboola/design'
import { useEffect, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { updateFromAgentReason, type AgentTemplateDetail } from './templateModel'

const PICK_ID = 'tpl-source-pick'

export interface OwnAgentChoice {
  value: string
  label: string
}

export function UpdateFromAgentDialog({
  template,
  agents,
  busy,
  onCancel,
  onConfirm,
}: {
  template: AgentTemplateDetail | null
  agents: OwnAgentChoice[]
  busy: boolean
  onCancel: () => void
  onConfirm: (template: AgentTemplateDetail, agentId?: string) => void
}) {
  const [pick, setPick] = useState('')
  useEffect(() => setPick(''), [template?.id])
  const choosing = template ? updateFromAgentReason(template) !== null : false
  return (
    <ConfirmAction
      open={template !== null}
      title={
        template
          ? choosing
            ? `Update “${template.name}” from one of your agents`
            : `Update “${template.name}” from “${template.source_agent_name ?? 'its agent'}”?`
          : ''
      }
      body={
        choosing
          ? 'The template gets that agent’s current role, instructions, tone and greeting, and remembers it for next time. Its name, description and sharing stay. Agents already made from it don’t change.'
          : 'The template gets the agent’s current role, instructions, tone and greeting. Its name, description and sharing stay. Agents already made from it don’t change.'
      }
      confirmLabel="Update template"
      busyLabel="Updating…"
      busy={busy}
      confirmDisabled={choosing && !pick}
      tone="primary"
      initialFocusId={choosing ? PICK_ID : undefined}
      onCancel={onCancel}
      onConfirm={() => template && onConfirm(template, choosing ? pick : undefined)}
    >
      {choosing ? (
        <FormGroup>
          <Label htmlFor={PICK_ID}>Agent</Label>
          <Select
            id={PICK_ID}
            sizing="medium"
            placeholder="Pick one of your agents"
            items={agents}
            value={pick}
            onValueChange={(value) => setPick(String(value))}
          />
        </FormGroup>
      ) : null}
    </ConfirmAction>
  )
}
