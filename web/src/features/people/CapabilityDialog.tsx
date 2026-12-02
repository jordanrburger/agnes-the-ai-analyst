import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { placeErrors } from '../../api/errorMessages'
import { DialogShell } from '../../patterns/DialogShell'
import { formatNumber } from '../../patterns/numberFormat'
import { CAPABILITIES_KEY, capabilitiesApi } from './capabilitiesApi'
import { PEOPLE_KEY } from './api'
import {
  CAPABILITY_DESCRIPTION_MAX,
  CAPABILITY_NAME_MAX,
  type AgentRef,
  type CapabilityOut,
} from './model'

export type CapabilityDialogMode =
  | { kind: 'declare' }
  | { kind: 'edit'; capability: CapabilityOut }
  | { kind: 'accept'; capability: CapabilityOut }

export interface CapabilityDialogProps {
  mode: CapabilityDialogMode
  agents: readonly AgentRef[]
  onClose: () => void
}

const ME = 'me'

const TITLES: Record<CapabilityDialogMode['kind'], string> = {
  declare: 'Declare a capability',
  edit: 'Edit capability',
  accept: 'Add capability',
}

function initialOf(mode: CapabilityDialogMode) {
  if (mode.kind === 'declare') return { name: '', description: '' }
  return { name: mode.capability.name, description: mode.capability.description ?? '' }
}

export function CapabilityDialog({ mode, agents, onClose }: CapabilityDialogProps) {
  const nameId = useId()
  const descriptionId = useId()
  const holderId = useId()
  const queryClient = useQueryClient()
  const initial = initialOf(mode)
  const [name, setName] = useState(initial.name)
  const [description, setDescription] = useState(initial.description)
  const [holder, setHolder] = useState(ME)

  const save = useMutation({
    mutationFn: () => {
      const text = description.trim()
      if (mode.kind === 'declare')
        return capabilitiesApi.declare({
          name: name.trim(),
          description: text === '' ? null : text,
          agent_id: holder === ME ? null : holder,
        })
      return capabilitiesApi.update(mode.capability.id, {
        name: name.trim(),
        description: text,
        accept: mode.kind === 'accept',
      })
    },
    meta: { success: 'Capability saved.', errorShownInline: true },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: CAPABILITIES_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      onClose()
    },
  })

  const server = placeErrors(save.error, {
    name: ['capability_name_taken', 'capability_name_invalid'],
    description: [],
    agent_id: ['capability_holder_forbidden'],
  })
  const at = server.at
  const trimmed = name.trim()
  const changed =
    trimmed !== initial.name.trim() ||
    description.trim() !== initial.description.trim() ||
    holder !== ME
  const reason =
    trimmed === ''
      ? 'Give the capability a name.'
      : trimmed.length > CAPABILITY_NAME_MAX
        ? `Keep the name to ${formatNumber(CAPABILITY_NAME_MAX)} characters.`
        : description.trim().length > CAPABILITY_DESCRIPTION_MAX
          ? `Keep the description to ${formatNumber(CAPABILITY_DESCRIPTION_MAX)} characters.`
          : mode.kind === 'edit' && !changed
            ? 'Nothing has changed yet.'
            : undefined
  const holders = [
    { value: ME, label: 'Me' },
    ...agents.map((agent) => ({ value: agent.id, label: agent.name })),
  ]

  return (
    <DialogShell
      open
      title={TITLES[mode.kind]}
      body="One kind of work you or your agent can be asked for. It counts as confirmed once someone who received that work says it helped."
      initialFocusId={nameId}
      dirty={mode.kind === 'accept' ? false : changed}
      error={server.rest}
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={save.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={save.isPending || reason !== undefined}
            disabledReason={reason}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      {mode.kind === 'declare' && agents.length > 0 && (
        <FormGroup state={at('agent_id') ? 'error' : 'default'}>
          <Label htmlFor={holderId}>For</Label>
          <Select id={holderId} items={holders} value={holder} onValueChange={setHolder} />
          {at('agent_id') && <FormGroup.Error role="alert">{at('agent_id')}</FormGroup.Error>}
        </FormGroup>
      )}
      <FormGroup state={at('name') ? 'error' : 'default'}>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={name}
          maxLength={CAPABILITY_NAME_MAX}
          placeholder="Refund disputes"
          onValueChange={setName}
        />
        <FormGroup.Help>
          {formatNumber(name.length)} / {formatNumber(CAPABILITY_NAME_MAX)}
        </FormGroup.Help>
        {at('name') && <FormGroup.Error role="alert">{at('name')}</FormGroup.Error>}
      </FormGroup>
      <FormGroup state={at('description') ? 'error' : 'default'}>
        <Label htmlFor={descriptionId}>Description</Label>
        <Textarea
          id={descriptionId}
          value={description}
          minRows={3}
          maxLength={CAPABILITY_DESCRIPTION_MAX}
          placeholder="Optional: what someone can bring to you"
          onValueChange={setDescription}
        />
        <FormGroup.Help>
          {formatNumber(description.length)} / {formatNumber(CAPABILITY_DESCRIPTION_MAX)}
        </FormGroup.Help>
        {at('description') && <FormGroup.Error role="alert">{at('description')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}
