import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { failureCode } from '../agent-settings/channels'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export type RevisionList = components['schemas']['RevisionList']
export type Revision = components['schemas']['RevisionSummary']

export const HISTORY_SHOWN = 6

export function instructionHistoryApi(api: ApiClient) {
  const revision = (agentId: string, revisionId: string) => ({
    path: { agent_id: agentId, revision_id: revisionId },
  })
  return {
    list: (agentId: string): Promise<RevisionList> =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/instruction-revisions', {
          params: { path: { agent_id: agentId }, query: { limit: HISTORY_SHOWN } },
        }),
      ),
    text: async (agentId: string, revisionId: string): Promise<string> =>
      (
        await unwrap(
          api.GET('/api/v1/agents/{agent_id}/instruction-revisions/{revision_id}', {
            params: revision(agentId, revisionId),
          }),
        )
      ).text,
    restore: async (agentId: string, revisionId: string): Promise<string> =>
      (
        await unwrap(
          api.POST('/api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore', {
            params: revision(agentId, revisionId),
          }),
        )
      ).text,
  }
}

export const SOURCE_WORDS: Readonly<Record<Revision['source'], string>> = {
  manual: 'Edited',
  proposal: 'Suggested change',
  rollback: 'Restored',
  import: 'Starting point',
}

const MESSAGES: Readonly<Record<string, string>> = {
  agent_not_owned: 'Only the agent’s owner can restore its instructions.',
  agent_not_found: 'This agent no longer exists.',
  revision_not_found: 'That version no longer exists.',
  revision_already_current: 'The agent already follows this version.',
  source_owned: 'This agent’s instructions come from a template-repo file. Change them there.',
  instructions_follow_artifact:
    'This agent follows an instruction artifact. Restore an earlier version of the artifact instead.',
  restore_needs_review:
    'This change came from a suggested change on a shared agent, so restoring it needs the owner’s and an admin’s approval.',
}

export const historyError = (failure: unknown): string =>
  MESSAGES[failureCode(failure)] ?? 'Something went wrong. Try again.'

export const historyHidden = (failure: unknown): boolean =>
  failure instanceof ApiError && [404, 409, 501].includes(failure.status)

export function historySummary(data: RevisionList | null | undefined): string {
  if (data === undefined) return '…'
  if (data === null) return 'Unavailable'
  const n = data.data.length
  if (!n) return 'No versions yet'
  return `${n}${data.has_more ? '+' : ''} ${pluralWord(n, 'version')}`
}

export function followNote(follow: RevisionList['instructions_follow']): string | null {
  if (follow === 'artifact')
    return 'This agent follows an instruction artifact. These are the instructions it keeps as a fallback; to go back to earlier instructions, restore an earlier version of the artifact.'
  if (follow === 'git')
    return 'This agent follows a file in the template repository. These are the instructions it keeps as a fallback; change the file to change what it follows.'
  return null
}

export function authorWords(revision: Revision): string {
  const who = revision.created_by ? revision.created_by_name || 'someone' : 'Agnes'
  return `by ${who} · ${pluralize(revision.chars, 'character')}`
}

export const previewLine = (revision: Revision): string =>
  revision.preview.split('\n')[0] || '(empty)'
