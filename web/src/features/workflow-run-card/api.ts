import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { workflowsApi } from '../workflows/api'

export type RunCard = components['schemas']['WorkflowRunCardOut']

export type RunCardRun = components['schemas']['RunCardRun']

export const runCardKey = (artifactId: string, offerId: string) =>
  ['workflow-run-card', artifactId, offerId] as const

export const runCardIdempotencyKey = (offerId: string) => `run-card:${offerId}`

const canonical = (value: unknown): string =>
  Array.isArray(value)
    ? `[${value.map(canonical).join(',')}]`
    : value !== null && typeof value === 'object'
      ? `{${Object.keys(value)
          .sort()
          .map(
            (key) => `${JSON.stringify(key)}:${canonical((value as Record<string, unknown>)[key])}`,
          )
          .join(',')}}`
      : JSON.stringify(value)

const digest = async (text: string): Promise<string> => {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export const testIdempotencyKey = async (
  offerId: string,
  input: Record<string, unknown> | null,
): Promise<string> =>
  input === null
    ? runCardIdempotencyKey(offerId)
    : `${runCardIdempotencyKey(offerId)}:${await digest(canonical(input))}`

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
        await testIdempotencyKey(card.offer_id, input),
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
