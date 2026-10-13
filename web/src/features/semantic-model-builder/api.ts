import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { BuilderTurnRequest } from '../../patterns'
import type { ApplyResult, ModelDraft, TurnResponse } from './draft'

export function semanticModelBuilderApi(api: ApiClient) {
  return {
    turn: (request: BuilderTurnRequest<ModelDraft>, signal: AbortSignal): Promise<TurnResponse> =>
      unwrap(api.POST('/api/semantic-models/builder/turn', { body: request, signal })),
    apply: (document: string, description: string): Promise<ApplyResult> =>
      unwrap(api.POST('/api/semantic-models/apply', { body: { document, description } })),
  }
}
