import { ApiError } from '../../api/errors'
import { errorCode } from '../agent-settings/autonomyModel'
import type { VoiceBody, VoiceSettings } from '../agent-settings/moreApi'
import { pluralize } from '../../patterns/pluralize'

export const VOICE_MESSAGES: Record<string, string> = {
  twilio_number_taken: 'Another agent already answers this phone number.',
  agent_extensions_exhausted:
    'Every agent extension on this instance is in use, so calls cannot be turned on for another agent.',
  prompt_bound_to_git:
    "This agent's prompt is bound to a template-repo file; an admin must unbind it first.",
  artifact_not_found: 'That artifact no longer exists, or you cannot open it.',
  instructions_too_long:
    "The artifact is too long to be an agent's instructions. Shorten it first.",
  instruction_artifact_owner_cannot_read:
    "The agent's owner cannot read the artifact. Share it with them first.",
  instruction_artifact_unreadable:
    "The artifact's published content could not be read right now. Try again; if it keeps failing, publish a new version.",
  artifacts_disabled: 'Artifacts are switched off on this instance.',
  requires_postgres_backend:
    'This needs the Postgres app-state backend, which this instance does not run.',
  invalid_voice_settings:
    'Check the voice name and the phone number. Write the number in international format, for example +420 followed by the number.',
}

const fallback = 'Something went wrong. Try again.'

export function voiceError(failure: unknown, unprocessable?: string): string {
  if (!(failure instanceof ApiError)) return fallback
  const code = errorCode(failure)
  if (failure.status === 501 || code === 'requires_postgres_backend')
    return VOICE_MESSAGES.requires_postgres_backend ?? fallback
  const mapped = VOICE_MESSAGES[code]
  if (mapped) return mapped
  if (failure.status === 422 && unprocessable) return VOICE_MESSAGES[unprocessable] ?? fallback
  const detail = failure.detail
  if (typeof detail === 'string' && detail) return detail
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const text = detail.message
    if (typeof text === 'string' && text) return text
  }
  return fallback
}

export const LANGUAGES = [
  { value: 'auto', label: 'Detect from the caller' },
  { value: 'cs', label: 'Czech' },
  { value: 'en', label: 'English' },
] as const

export type Language = VoiceBody['language_hint']

export interface VoiceForm {
  enabled: boolean
  voiceName: string
  language: Language
  number: string
  requirePin: boolean
}

export const languageOf = (value: string): Language =>
  value === 'cs' || value === 'en' ? value : 'auto'

export const voiceFormOf = (settings: VoiceSettings): VoiceForm => ({
  enabled: settings.enabled,
  voiceName: settings.voice_name ?? '',
  language: languageOf(settings.language_hint),
  number: settings.twilio_number ?? '',
  requirePin: settings.require_pin,
})

export const voiceBody = (form: VoiceForm): VoiceBody => ({
  enabled: form.enabled,
  voice_name: form.voiceName.trim() || null,
  language_hint: form.language,
  twilio_number: form.number.replace(/[\s()-]/g, '') || null,
  require_pin: form.requirePin,
})

export const voicePending = (form: VoiceForm, settings: VoiceSettings): boolean =>
  JSON.stringify(voiceBody(form)) !== JSON.stringify(voiceBody(voiceFormOf(settings)))

export function voiceSummary(settings: VoiceSettings | null | undefined): string {
  if (settings === undefined) return '…'
  if (!settings) return 'Unavailable'
  if (!settings.enabled) return 'Off'
  return settings.twilio_number ? `On · ${settings.twilio_number}` : 'On'
}

export function usageLines(settings: VoiceSettings): [string, string] {
  const { usage, limits } = settings
  return [
    `This month: ${pluralize(usage.calls_this_month, 'call')}, ${usage.minutes_this_month} of ${limits.monthly_minutes} minutes.${usage.active_calls ? ` On a call now: ${usage.active_calls}.` : ''}`,
    `Up to ${limits.max_concurrent_calls} calls at once, each up to ${limits.max_call_minutes} minutes.`,
  ]
}

const vcardText = (value: string): string =>
  value
    .replace(/\\/g, '\\\\')
    .replace(/\n/g, '\\n')
    .replace(/([,;])/g, '\\$1')

export function vcard(name: string, settings: VoiceSettings): string {
  return `${[
    'BEGIN:VCARD',
    'VERSION:3.0',
    `FN:${vcardText(name)}`,
    `N:${vcardText(name)};;;;`,
    `TEL;TYPE=VOICE:${settings.dial_string ?? ''}`,
    `NOTE:${vcardText(`Agent extension ${settings.extension ?? ''} on ${settings.switchboard_number ?? ''}`)}`,
    'END:VCARD',
  ].join('\r\n')}\r\n`
}

export function instructionsSummary(
  state: { artifact_id?: string | null; warning?: string | null } | null | undefined,
): string {
  if (state === undefined) return '…'
  if (!state?.artifact_id) return 'Stored prompt'
  return state.warning ? 'Unavailable' : 'From an artifact'
}
