import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type PreparedNumbersList = components['schemas']['PreparedNumbersList']
export type PreparedNumbersItem = components['schemas']['PreparedNumbersItem']
export type PreparedNumbersState = components['schemas']['PreparedNumbersState']

export const PREPARED_NUMBERS_KEY = ['prepared-numbers', 'mine']
export const preparedStateKey = (artifactId: string) => ['prepared-numbers', 'state', artifactId]

const artifactPath = (artifactId: string) => ({ params: { path: { artifact_id: artifactId } } })

export function preparedNumbersApi(api: ApiClient) {
  return {
    list: (): Promise<PreparedNumbersList> => unwrap(api.GET('/api/me/prepared-numbers')),
    offForAll: () => unwrap(api.DELETE('/api/me/prepared-numbers')),
    state: (artifactId: string): Promise<PreparedNumbersState> =>
      unwrap(api.GET('/api/me/prepared-numbers/{artifact_id}', artifactPath(artifactId))),
    on: (artifactId: string): Promise<PreparedNumbersState> =>
      unwrap(api.PUT('/api/me/prepared-numbers/{artifact_id}', artifactPath(artifactId))),
    off: (artifactId: string): Promise<PreparedNumbersState> =>
      unwrap(api.DELETE('/api/me/prepared-numbers/{artifact_id}', artifactPath(artifactId))),
  }
}

export const CONSENT_TEXT =
  'will keep your numbers for this report encrypted and compute them again each working-day morning with your own sign-in, also while you are away. It hands them only to you: to no colleague, author, admin or agent. Switching off deletes the kept numbers at once.'

const STATE_TEXT: Record<PreparedNumbersItem['state'], string> = {
  active: 'Prepared each working-day morning',
  paused_signin: 'Paused: reconnect your sign-in',
  paused_failures: 'Paused after three failed preparations; opening the report resumes it',
  paused_budget: "Paused: the report's daily limit was used up; opening the report resumes it",
  paused_capacity: 'Not prepared today: capacity',
  paused_inactive: 'Paused: not opened for a while; opening the report resumes it',
  needs_reconsent: 'The report changed; confirm on the report to keep your numbers ready',
}

export const stateText = (state: PreparedNumbersItem['state']): string => STATE_TEXT[state]
