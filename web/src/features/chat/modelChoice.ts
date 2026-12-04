import type { ModelOption, ModelSelection } from './api'

export const AUTOMATIC_LABEL = 'Automatic'
export const AUTOMATIC_HINT = 'The model is picked for you'
export const MODEL_FILTER_LABEL = 'Filter by model or provider'
export const NO_MODEL_MATCH = 'No matching models'
export const PICKER_TITLE = 'Choose the model and provider for this conversation'
export const BUSY_REASON = 'Wait for the answer to finish, then change the model'
export const SAVING_REASON = 'The model is being saved'
export const LOAD_FAILED_REASON =
  "Couldn't load the models you can choose. Reload the page to try again."
export const KEEP_LABEL = 'Keep current model'
export const SWITCH_LABEL = 'Switch model'

export const lockedTitle = (model: string) => `This agent always runs on ${model}`

export const providerLabel = (option: ModelOption) => option.provider_label ?? option.provider

export const modelLabel = (option: ModelOption | null) => {
  if (!option) return AUTOMATIC_LABEL
  const provider = providerLabel(option)
  return provider ? `${option.model} · ${provider}` : option.model
}

export const sameModel = (one: ModelSelection | null, other: ModelSelection | null) =>
  one?.model === other?.model && (one?.provider ?? null) === (other?.provider ?? null)

export const modelOptionKey = ({ model, provider }: ModelSelection) =>
  JSON.stringify([provider ?? null, model])

export const cacheIsWarm = (lastReplyAt: number, now: number, seconds: number) =>
  lastReplyAt > 0 && seconds > 0 && now - lastReplyAt < seconds * 1000

export const HISTORY_PAGE_LIMIT = 500

export const lastAnswerAt = (
  messages: readonly { role: string; createdAt?: string }[],
  newest: string | null | undefined,
) =>
  messages.length >= HISTORY_PAGE_LIMIT && newest
    ? newest
    : messages.reduce<string | undefined>(
        (at, message) => (message.role === 'assistant' ? (message.createdAt ?? at) : at),
        undefined,
      )

export const switchTitle = (wanted: ModelOption | null) => `Switch to ${modelLabel(wanted)}?`

export const SWITCH_BODY =
  'The last answer is still cached, which makes your next message cheaper. Changing the model or provider can prevent reuse of that cache and increase the cost of the next message.'

export class ModelChoiceRefused extends Error {}

const REFUSALS: Record<string, string> = {
  turn_in_progress:
    "The model can't change while an answer is being written. Try again when it finishes.",
  model_choice_locked: 'This agent always runs on its own model, so the model was not changed.',
  model_not_allowed: 'That model is no longer offered. Pick another one.',
  model_choice_unavailable: "A model can't be chosen for this conversation.",
}

export const isRefusal = (code: string) => code in REFUSALS

export const NOT_SENT = 'Your message was not sent. Send it again when you are ready.'

export const refusalCopy = (code: string) =>
  REFUSALS[code] ?? "Couldn't change the model. Try again."
