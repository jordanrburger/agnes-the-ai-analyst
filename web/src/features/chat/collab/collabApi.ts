import { useRouteContext } from '@tanstack/react-router'
import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import type { components } from '../../../api/schema'

type Schemas = components['schemas']

export type SessionList = Schemas['SessionListOut']
export type SessionSummary = Schemas['SessionSummaryOut']
export type MyInvitation = Schemas['MyInvitationOut']
export type Session = Schemas['SessionOut']
export type HarnessScope = Schemas['HarnessScope']
export type HarnessOptions = Schemas['HarnessOptionsOut']
export type HarnessUse = Schemas['HarnessUseOut']
export type GuardRails = Schemas['GuardRailsOut']

export const EMPTY_SCOPE: HarnessScope = { connections: [], data: false, skills: false }

export interface PromoteInput {
  conversationId: string | null
  title: string
  goal: string
  invitees: string[]
  message: string
  guardRails: string
  scope: HarnessScope
}

const session = (session_id: string) => ({ params: { path: { session_id } } })

export const collabApi = (api: ApiClient) => ({
  list: (): Promise<SessionList> => unwrap(api.GET('/api/v1/collaborative-sessions')),
  get: (id: string): Promise<Session> =>
    unwrap(api.GET('/api/v1/collaborative-sessions/{session_id}', session(id))),
  options: (): Promise<HarnessOptions> => unwrap(api.GET('/api/v1/me/harness-options')),
  promote: (input: PromoteInput): Promise<Session> =>
    unwrap(
      api.POST('/api/v1/collaborative-sessions', {
        body: {
          conversation_id: input.conversationId,
          title: input.title,
          goal: input.goal || null,
          invitees: input.invitees,
          message: input.message || null,
          guard_rails: input.guardRails,
          consent: true,
          scope: input.scope,
        },
      }),
    ),
  invite: (id: string, invitees: string[], message: string) =>
    unwrap(
      api.POST('/api/v1/collaborative-sessions/{session_id}/invitations', {
        ...session(id),
        body: { invitees, message: message || null },
      }),
    ),
  accept: (
    id: string,
    invitationId: string,
    guardRails: string,
    scope: HarnessScope,
  ): Promise<Session> =>
    unwrap(
      api.POST('/api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/accept', {
        params: { path: { session_id: id, invitation_id: invitationId } },
        body: { guard_rails: guardRails, consent: true, scope },
      }),
    ),
  decline: (id: string, invitationId: string) =>
    unwrap(
      api.POST('/api/v1/collaborative-sessions/{session_id}/invitations/{invitation_id}/decline', {
        params: { path: { session_id: id, invitation_id: invitationId } },
      }),
    ),
  guardRails: (id: string): Promise<GuardRails> =>
    unwrap(api.GET('/api/v1/collaborative-sessions/{session_id}/guard-rails/me', session(id))),
  saveGuardRails: (id: string, markdown: string, scope: HarnessScope): Promise<GuardRails> =>
    unwrap(
      api.PUT('/api/v1/collaborative-sessions/{session_id}/guard-rails/me', {
        ...session(id),
        body: { markdown, scope },
      }),
    ),
  uses: async (id: string): Promise<HarnessUse[]> =>
    (
      await unwrap(
        api.GET('/api/v1/collaborative-sessions/{session_id}/harness-uses', {
          params: { path: { session_id: id }, query: { limit: 100 } },
        }),
      )
    ).data,
})

export type CollabClient = ReturnType<typeof collabApi>

export const collabKeys = {
  list: ['collaborative-sessions'] as const,
  session: (id: string) => ['collaborative-sessions', id] as const,
  options: ['collaborative-sessions', 'harness-options'] as const,
  guardRails: (id: string) => ['collaborative-sessions', id, 'guard-rails'] as const,
  uses: (id: string) => ['collaborative-sessions', id, 'uses'] as const,
}

export const sessionHref = (id: string, threadId?: string | null): string =>
  `/chat?channel=${encodeURIComponent(id)}${threadId ? `&channel_thread=${encodeURIComponent(threadId)}` : ''}`

export const useCollaborativeSessionsOn = (): boolean =>
  useRouteContext({ from: '__root__' }).bootstrap.flags?.guards.collaborative_sessions === true
