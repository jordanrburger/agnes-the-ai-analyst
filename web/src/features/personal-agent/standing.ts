import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { humanError, type PlacedErrors } from '../../api/errorMessages'
import type { components } from '../../api/schema'

export type StandingInstruction = components['schemas']['InstructionOut']
export type StandingInstructionList = components['schemas']['InstructionListOut']

export const standingKeys = (agentId: string) => ['me', 'standing-instructions', agentId] as const

const MESSAGES: Record<string, string> = {
  too_many_instructions:
    'You have reached the limit of instructions for this agent. Remove one first.',
  instructions_too_long:
    'Your instructions for this agent are as long as they can be. Shorten or remove one first.',
  instruction_empty: 'Write the instruction first.',
  instruction_too_long: 'That instruction is too long. Shorten it.',
  instruction_not_found: 'That instruction no longer exists.',
  revision_superseded: 'It changed since you opened it, so your edit was not saved.',
  revision_not_found: 'That change could not be found.',
  undo_superseded: 'It changed again since, so it was left as it is.',
  already_undone: 'That change was already undone.',
  only_the_agent_owner_shares: 'Only the agent’s owner can share instructions.',
  standing_instructions_disabled: 'Standing instructions are switched off.',
}

export function standingFailureCode(error: unknown): string | null {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail && typeof detail === 'object' && 'code' in detail)
      return String((detail as { code: unknown }).code)
  }
  return null
}

export function standingFailure(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail && typeof detail === 'object' && 'code' in detail) {
      const known = MESSAGES[String((detail as { code: unknown }).code)]
      if (known) return known
    }
  }
  return humanError(error)
}

export const INSTRUCTION_TEXT_FIELD = {
  text: ['instruction_empty', 'instruction_too_long'],
} as const

export function instructionTextError(error: unknown, placed: PlacedErrors): string | undefined {
  const text = placed.at('text')
  const code = standingFailureCode(error)
  return text && code !== null && MESSAGES[code] ? standingFailure(error) : text
}

export function standingApi(api: ApiClient) {
  const path = (agentId: string) => ({ agent_id: agentId })
  const item = (agentId: string, instructionId: string) => ({
    agent_id: agentId,
    instruction_id: instructionId,
  })
  return {
    list: (agentId: string) =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/standing-instructions', {
          params: { path: path(agentId) },
        }),
      ),
    add: (agentId: string, text: string) =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/standing-instructions', {
          params: { path: path(agentId) },
          body: { text },
        }),
      ),
    edit: (agentId: string, instructionId: string, text: string, expectedRevisionId: string) =>
      unwrap(
        api.PATCH('/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}', {
          params: { path: item(agentId, instructionId) },
          body: { text, expected_revision_id: expectedRevisionId },
        }),
      ),
    remove: (agentId: string, instructionId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}', {
          params: { path: item(agentId, instructionId) },
        }),
      ),
    share: (agentId: string, instructionId: string) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing', {
          params: { path: item(agentId, instructionId) },
        }),
      ),
    unshare: (agentId: string, instructionId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}/sharing', {
          params: { path: item(agentId, instructionId) },
        }),
      ),
    undo: (agentId: string, revisionId: string) =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo', {
          params: { path: { agent_id: agentId, revision_id: revisionId } },
        }),
      ),
  }
}

export type StandingApi = ReturnType<typeof standingApi>
