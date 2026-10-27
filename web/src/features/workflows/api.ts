import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  WorkflowActivation,
  WorkflowConsent,
  WorkflowDeputies,
  WorkflowDeputy,
  WorkflowHandover,
  WorkflowListItem,
  WorkflowPause,
  WorkflowReadiness,
  WorkflowShow,
} from './types'

export const LIST_LIMIT = 200
const MAX_PAGES = 50

export interface PersonMatch {
  user_id: string
  email: string
  name?: string | null
}

export function workflowsApi(api: ApiClient) {
  return {
    list: async (): Promise<WorkflowListItem[]> => {
      const all: WorkflowListItem[] = []
      for (let page = 0; page < MAX_PAGES; page++) {
        const rows = (
          await unwrap(
            api.GET('/api/workflows', {
              params: { query: { limit: LIST_LIMIT, offset: page * LIST_LIMIT } },
            }),
          )
        ).data
        all.push(...rows)
        if (rows.length < LIST_LIMIT) break
      }
      return all
    },
    show: (id: string, version?: number | null, before?: number | null): Promise<WorkflowShow> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}', {
          params: {
            path: { artifact_id: id } as never,
            query: {
              ...(version ? { version } : {}),
              ...(before ? { versions_before: before } : {}),
            },
          },
        }),
      ),
    readiness: (
      id: string,
      probe: boolean,
      version: number | null = null,
      acknowledged: string[] = [],
    ): Promise<WorkflowReadiness> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/readiness', {
          params: {
            path: { artifact_id: id },
            query: {
              probe,
              ...(version ? { version } : {}),
              ...(acknowledged.length > 0 ? { acknowledged } : {}),
            },
          },
        }),
      ),
    activate: (id: string, version: number, acknowledged: string[]): Promise<WorkflowActivation> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/activation', {
          params: { path: { artifact_id: id } },
          body: { version, acknowledged },
        }),
      ),
    deactivate: (id: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/activation', {
          params: { path: { artifact_id: id } },
        }),
      ),
    pause: (id: string): Promise<WorkflowPause> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/pause', { params: { path: { artifact_id: id } } }),
      ),
    resume: (id: string): Promise<WorkflowPause> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/resume', { params: { path: { artifact_id: id } } }),
      ),
    consents: async (id: string): Promise<WorkflowConsent[]> =>
      (
        await unwrap(
          api.GET('/api/workflows/{artifact_id}/consents', {
            params: { path: { artifact_id: id } },
          }),
        )
      ).data,
    grantConsent: (
      id: string,
      body: { connection: string; operations: string[]; resources?: string[] | null },
    ): Promise<WorkflowConsent> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/consents', {
          params: { path: { artifact_id: id } },
          body: { ...body, succession_allowed: false },
        }),
      ),
    revokeConsent: (id: string, consentId: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/consents/{consent_id}', {
          params: { path: { artifact_id: id, consent_id: consentId } },
        }),
      ),
    deputies: (id: string): Promise<WorkflowDeputies> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/deputies', { params: { path: { artifact_id: id } } }),
      ),
    setDeputy: (id: string, deputyId: string, endsAt: string): Promise<WorkflowDeputy> =>
      unwrap(
        api.PUT('/api/workflows/{artifact_id}/deputies/{deputy_user_id}', {
          params: { path: { artifact_id: id, deputy_user_id: deputyId } },
          body: { ends_at: endsAt },
        }),
      ),
    removeDeputy: (id: string, deputyId: string) =>
      unwrap(
        api.DELETE('/api/workflows/{artifact_id}/deputies/{deputy_user_id}', {
          params: { path: { artifact_id: id, deputy_user_id: deputyId } },
        }),
      ),
    handover: (id: string, newOwner: string): Promise<WorkflowHandover> =>
      unwrap(
        api.POST('/api/workflows/{artifact_id}/handover', {
          params: { path: { artifact_id: id } },
          body: { new_owner_user_id: newOwner },
        }),
      ),
    people: async (term: string): Promise<PersonMatch[]> =>
      (await unwrap(api.GET('/api/artifacts/people', { params: { query: { q: term } } }))).data ??
      [],
  }
}

export type WorkflowsApi = ReturnType<typeof workflowsApi>
