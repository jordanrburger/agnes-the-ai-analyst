import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { workflowsApi } from '../workflows/api'

export type RunCard = components['schemas']['WorkflowRunCardOut']

export type RunCardRun = components['schemas']['RunCardRun']

export const runCardKey = (artifactId: string, offerId: string) =>
  ['workflow-run-card', artifactId, offerId] as const

export const runCardIdempotencyKey = (offerId: string) => `run-card:${offerId}`

export const testIdempotencyKey = (offerId: string): string =>
  `${runCardIdempotencyKey(offerId)}:${Date.now().toString(36)}`

const runPath = (artifactId: string, runId: string) =>
  `/workflows/${encodeURIComponent(artifactId)}?tab=runs&run=${encodeURIComponent(runId)}`

export function workflowRunCardApi(api: ApiClient) {
  const workflows = workflowsApi(api)
  return {
    card: (card: Pick<RunCard, 'artifact_id' | 'offer_id' | 'activation_id'>): Promise<RunCard> =>
      unwrap(
        api.GET('/api/workflows/{artifact_id}/run-card', {
          params: {
            path: { artifact_id: card.artifact_id },
            query: { offer: card.offer_id, activation: card.activation_id ?? undefined },
          },
        }),
      ),
    run: async (card: RunCard, input: Record<string, unknown> | null): Promise<void> => {
      const key = runCardIdempotencyKey(card.offer_id)
      if (input !== null) {
        await workflows.submitForm(card.artifact_id, {
          activation_id: card.activation_id ?? '',
          input,
          idempotency_key: key,
        })
        return
      }
      await workflows.startRun(card.artifact_id, key, card.activation_id ?? undefined)
    },
    test: async (card: RunCard, input: Record<string, unknown> | null): Promise<RunCardRun> => {
      const run = await workflows.startTestRun(
        card.artifact_id,
        undefined,
        input ?? undefined,
        testIdempotencyKey(card.offer_id),
        card.activation_id ?? undefined,
      )
      return {
        id: run.id,
        mode: run.mode,
        state: run.state,
        href: runPath(card.artifact_id, run.id),
      }
    },
  }
}

export type WorkflowRunCardClient = ReturnType<typeof workflowRunCardApi>
