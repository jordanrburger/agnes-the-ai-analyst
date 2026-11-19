import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { call, PEOPLE_KEY } from './api'
import { personName, unitLabel, type AgentAccountability, type AgentRef } from './model'

export const LEADS_UNIT_MAX = 80

export interface PlaceValues {
  parent_agent_id: string | null
  unit_path: string[] | null
  backup_user_id: string | null
  leads_unit: string | null
}

export type PlacePatch = Partial<PlaceValues>

export interface AgentContact {
  user_id: string
  email: string
  name: string | null
}

interface PickerAgent {
  id: string
  name: string | null
  status: string | null
  mine: boolean
  is_default: boolean
}

interface PlaceSaved {
  accountability?: AgentAccountability
}

const agentPath = (agentId: string) => `/api/v1/agents/${encodeURIComponent(agentId)}`

export const placeKeys = {
  contacts: (agentId: string) => [...PEOPLE_KEY, 'place', 'contacts', agentId] as const,
  parents: (agentId: string) => [...PEOPLE_KEY, 'place', 'parents', agentId] as const,
}

export const placeApi = {
  save: (agentId: string, patch: PlacePatch): Promise<PlaceSaved> =>
    call('PUT', agentPath(agentId), patch),
  contacts: async (agentId: string): Promise<AgentContact[]> =>
    (await call<{ data: AgentContact[] }>('GET', `${agentPath(agentId)}/contacts`)).data,
  parents: async (agentId: string): Promise<AgentRef[]> => {
    const body = await call<{ data: PickerAgent[] }>('GET', '/api/v1/agents?view=picker')
    return body.data
      .filter(
        (agent) =>
          agent.mine && !agent.is_default && agent.status === 'ready' && agent.id !== agentId,
      )
      .map((agent) => ({ id: agent.id, name: agent.name?.trim() || 'Untitled agent' }))
  },
}

export function placeOf(accountability: AgentAccountability): PlaceValues {
  return {
    parent_agent_id: accountability.parent?.id ?? null,
    unit_path: accountability.unit_source === 'agent' ? (accountability.unit_path ?? null) : null,
    backup_user_id: accountability.backup?.user_id ?? null,
    leads_unit: accountability.leads_unit?.name ?? null,
  }
}

export function undoPatch(before: PlaceValues, patch: PlacePatch): PlacePatch {
  const back: PlacePatch = {}
  if ('parent_agent_id' in patch) {
    back.parent_agent_id = before.parent_agent_id
    back.unit_path = before.unit_path
  }
  if ('unit_path' in patch) back.unit_path = before.unit_path
  if ('backup_user_id' in patch) back.backup_user_id = before.backup_user_id
  if ('leads_unit' in patch) back.leads_unit = before.leads_unit
  return back
}

const PARENT_WORDS: Record<string, string> = {
  parent_not_found: 'That agent no longer exists. Pick another one.',
  parent_other_owner: 'An agent can only sit under another agent of the same person.',
  parent_self: 'An agent cannot sit under itself.',
  parent_cycle: 'That agent already sits under this one, so this one cannot sit under it.',
}

const BACKUP_WORDS: Record<string, string> = {
  backup_not_found: 'That person no longer has an account. Pick someone else.',
  backup_not_person: 'A backup must be a person, not a service account.',
  backup_inactive: 'That person’s account is deactivated. Pick someone else.',
  backup_is_owner: 'The owner cannot be the agent’s own backup.',
}

function detailOf(error: ApiError): { code?: string; reason?: string } {
  const detail = error.detail
  if (!detail || typeof detail !== 'object') return { code: error.code }
  const { code, reason, error: named } = detail as Record<string, unknown>
  return {
    code: typeof named === 'string' ? named : typeof code === 'string' ? code : error.code,
    reason: typeof reason === 'string' ? reason : undefined,
  }
}

export function placeRefusal(error: unknown): string | undefined {
  if (!error) return undefined
  if (!(error instanceof ApiError)) return 'The change could not be saved. Try again.'
  const { code, reason } = detailOf(error)
  if (code === 'agent_parent_invalid')
    return (reason && PARENT_WORDS[reason]) ?? 'This agent cannot sit under that one.'
  if (code === 'agent_backup_invalid')
    return (reason && BACKUP_WORDS[reason]) ?? 'That person cannot be the backup.'
  if (code === 'agent_unit_follows_parent')
    return 'An agent under another agent follows that agent’s unit. Take it out from under the other agent first.'
  if (code === 'agent_unit_unknown')
    return 'The directory no longer has that unit. Pick another one.'
  if (code === 'agent_unit_name_invalid')
    return `A unit name has 1 to ${LEADS_UNIT_MAX} characters and no slash.`
  if (code === 'agent_unit_name_taken')
    return 'Another unit with that name already sits in the same unit. Pick another name.'
  if (code === 'agent_unit_lead_invalid')
    return 'The Personal agent cannot lead a unit. Use one of your other agents.'
  if (code === 'people_disabled') return 'The People section is switched off on this instance.'
  if (code === 'agent_not_owned' || error.status === 403)
    return 'Only the agent’s owner can change where it sits.'
  if (error.status === 404) return 'This agent no longer exists.'
  return 'The change could not be saved. Try again.'
}

export const LEADS_UNIT_FIELD_CODES = ['agent_unit_name_invalid', 'agent_unit_name_taken']

export function placeRefusalCode(error: unknown): string | undefined {
  return error instanceof ApiError ? detailOf(error).code : undefined
}

export interface PlaceNames {
  agents: ReadonlyMap<string, string>
  people: ReadonlyMap<string, AgentContact>
}

export function placeSaidText(patch: PlacePatch, names: PlaceNames): string {
  if ('leads_unit' in patch)
    return patch.leads_unit
      ? `The agent leads ${patch.leads_unit} now.`
      : 'The agent no longer leads a unit.'
  if ('backup_user_id' in patch) {
    const id = patch.backup_user_id
    const person = id ? names.people.get(id) : undefined
    if (!id) return 'The agent has no backup now.'
    return `${person ? personName(person) : 'That colleague'} is the backup now.`
  }
  if ('parent_agent_id' in patch) {
    const id = patch.parent_agent_id
    if (!id) return 'The agent no longer sits under another agent.'
    return `The agent sits under ${names.agents.get(id) ?? 'that agent'} now.`
  }
  const path = patch.unit_path
  return path && path.length > 0
    ? `The agent sits in ${unitLabel(path)} now.`
    : 'The agent follows its owner’s unit now.'
}

interface SaveInput {
  patch: PlacePatch
  before: PlaceValues
  undo?: boolean
}

export function usePlaceSave(
  agentId: string,
  names: PlaceNames,
  onSaved: (accountability: AgentAccountability) => void,
) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: ({ patch }: SaveInput) => placeApi.save(agentId, patch),
    meta: { errorShownInline: true },
    onSuccess: (saved, { patch, before, undo }) => {
      if (saved.accountability) onSaved(saved.accountability)
      void Promise.all([
        queryClient.invalidateQueries({ queryKey: ['agents-index'] }),
        queryClient.invalidateQueries({ queryKey: ['agents'] }),
        queryClient.invalidateQueries({ queryKey: PEOPLE_KEY }),
      ])
      if (undo) {
        toast.success('Put back where it was.')
        return
      }
      const after = saved.accountability ? placeOf(saved.accountability) : before
      toast.success(placeSaidText(patch, names), {
        action: {
          label: 'Undo',
          onClick: () =>
            save.mutate(
              { patch: undoPatch(before, patch), before: after, undo: true },
              {
                onError: (failure) =>
                  toast.error(placeRefusal(failure) ?? 'The change could not be undone.'),
              },
            ),
        },
      })
    },
  })
  return save
}
