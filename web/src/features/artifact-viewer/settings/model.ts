import type { components } from '../../../api/schema'

export type SettingsContext = components['schemas']['ArtifactSettingsContext']
export type DataSettings = components['schemas']['ArtifactDataSettings']
export type ArtifactWithSettings = components['schemas']['ArtifactDetail']

export type Presentation = 'off' | 'available' | 'start'
export type DataMode = 'none' | 'shared' | 'viewer'

export interface Draft {
  comments_open: boolean
  comments_visible: boolean
  form_responses: boolean
  status: 'draft' | 'final'
  expires: string
  remind_days: string
  remind_agent: string
  remind_editors: boolean
  presentation: Presentation
  reader_menu: boolean
  hidden: string[]
  chat_enabled: boolean
  chat_agent: string
  chat_questions: string
  data_mode: DataMode
  identity: string
  cadence: string
  remote: boolean
}

export type SectionId = 'access' | 'lifecycle' | 'readers' | 'chat' | 'data'

export const SECTION_FIELDS: Record<SectionId, (keyof Draft)[]> = {
  access: ['comments_open', 'comments_visible', 'form_responses'],
  lifecycle: ['status', 'expires', 'remind_days', 'remind_agent', 'remind_editors'],
  readers: ['presentation', 'reader_menu', 'hidden'],
  chat: ['chat_enabled', 'chat_agent', 'chat_questions'],
  data: ['data_mode', 'identity', 'cadence', 'remote'],
}

export function initialDraft(
  a: ArtifactWithSettings,
  ctx: SettingsContext,
  data: DataSettings | undefined,
): Draft {
  const presentation = (a.presentation ?? 'available') as Presentation
  return {
    comments_open: a.comments_open === true,
    comments_visible: a.comments_visible === true,
    form_responses: a.form_responses === true,
    status: a.status === 'final' ? 'final' : 'draft',
    expires: a.expires_at ? String(a.expires_at).slice(0, 10) : '',
    remind_days: a.expiry_reminder_days == null ? '' : String(a.expiry_reminder_days),
    remind_agent: ctx.remind_agent_ref ?? '',
    remind_editors: a.expiry_remind_editors === true,
    presentation: ['off', 'available', 'start'].includes(presentation) ? presentation : 'available',
    reader_menu: a.reader_menu !== false,
    hidden: (ctx.reader_menu_items ?? []).filter((i) => !i.checked).map((i) => i.key),
    chat_enabled: a.chat_enabled === true,
    chat_agent: a.chat_agent_id ?? '',
    chat_questions: (a.chat_suggested_questions ?? []).join('\n'),
    data_mode: (data?.data_mode ?? 'none') as DataMode,
    identity: data?.data_identity_user_id ?? '',
    cadence: String(data?.refresh_min_interval_s ?? 3600),
    remote: data?.remote_allowed === true,
  }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

export function changed(draft: Draft, base: Draft): Set<keyof Draft> {
  const out = new Set<keyof Draft>()
  for (const key of Object.keys(draft) as (keyof Draft)[]) {
    if (!same(draft[key], base[key])) out.add(key)
  }
  return out
}

export function dirtySections(draft: Draft, base: Draft): SectionId[] {
  const keys = changed(draft, base)
  return (Object.keys(SECTION_FIELDS) as SectionId[]).filter((s) =>
    SECTION_FIELDS[s].some((k) => keys.has(k)),
  )
}

export type Problem = { section: SectionId; message: string }

export function settingsPatch(
  draft: Draft,
  base: Draft,
  opts: { remindEnforced: boolean; menuKeys: string[] },
): { body: Record<string, unknown>; problem: Problem | null } {
  const keys = changed(draft, base)
  const body: Record<string, unknown> = {}
  for (const k of ['comments_open', 'comments_visible', 'form_responses'] as const)
    if (keys.has(k)) body[k] = draft[k]
  if (SECTION_FIELDS.lifecycle.some((k) => keys.has(k))) {
    body.status = draft.status
    if (draft.status === 'final' && keys.has('expires')) body.expires_at = draft.expires || null
    if (!opts.remindEnforced && keys.has('remind_days')) {
      const raw = draft.remind_days.trim()
      if (raw === '') body.expiry_reminder_days = null
      else if (!/^\d+$/.test(raw) || Number(raw) > 365)
        return {
          body,
          problem: {
            section: 'lifecycle',
            message: 'Remind before expiry (days) must be a whole number between 0 and 365.',
          },
        }
      else body.expiry_reminder_days = Number(raw)
    }
    body.expiry_remind_editors = draft.remind_editors
    if (keys.has('remind_agent')) body.expiry_reminder_agent_id = draft.remind_agent.trim() || null
  }
  if (SECTION_FIELDS.readers.some((k) => keys.has(k))) {
    body.presentation = draft.presentation
    body.reader_menu = draft.reader_menu
    body.reader_menu_hidden = opts.menuKeys.filter((k) => draft.hidden.includes(k))
  }
  if (keys.has('chat_enabled')) body.chat_enabled = draft.chat_enabled
  if (keys.has('chat_agent')) body.chat_agent_id = draft.chat_agent || null
  if (keys.has('chat_questions'))
    body.chat_suggested_questions = draft.chat_questions
      .split('\n')
      .map((q) => q.trim())
      .filter(Boolean)
  return { body, problem: null }
}

export function dataPut(
  draft: Draft,
  base: Draft,
  opts: { hasAccounts: boolean; remoteShown: boolean },
): { body: Record<string, unknown> | null; problem: Problem | null } {
  if (!SECTION_FIELDS.data.some((k) => changed(draft, base).has(k)))
    return { body: null, problem: null }
  if (draft.data_mode === 'shared' && !draft.identity)
    return {
      body: null,
      problem: {
        section: 'data',
        message: opts.hasAccounts
          ? 'Choose the technical account the numbers are fetched with.'
          : 'No technical account is available yet — ask an admin to allow one for artifacts.',
      },
    }
  const body: Record<string, unknown> = {
    data_mode: draft.data_mode,
    refresh_min_interval_s: Number(draft.cadence) || 3600,
  }
  if (opts.remoteShown) body.remote_allowed = draft.remote
  if (draft.data_mode === 'shared') body.data_identity_user_id = draft.identity
  return { body, problem: null }
}
