import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { StatusTone } from '../../patterns/statusWords'
import { cadenceWords, type Cadence } from '../../patterns/cadence'
import { cadenceProblem, composeCadence, parseCadence } from './cadence'

export type AgentSchedule = components['schemas']['AgentScheduleRowOut']
export type AgentSchedules = components['schemas']['AgentSchedulesOut']
export type ScheduleOut = components['schemas']['ScheduleOut']
export type SkillEntry = components['schemas']['SkillEntry']
export type SuggestedSchedule = components['schemas']['SuggestedSchedule']
type UpdateBody = components['schemas']['UpdateScheduleRequest']
type CreateBody = components['schemas']['CreateScheduleRequest']

export const SCHEDULE_LIMIT = 20
export const NAME_MAX = 64
export const TEMPLATE_SCHEDULE_PROMPT = 'Run your usual check and report what you find.'

function countOf(body: unknown): number | null {
  if (typeof body !== 'object' || body === null || !('count' in body)) return null
  return typeof body.count === 'number' ? body.count : null
}

export function builderSchedulesApi(api: ApiClient) {
  const item = (slug: string, scheduleId: string) => ({ slug, schedule_id: scheduleId })
  return {
    list: (slug: string): Promise<AgentSchedules> =>
      unwrap(api.GET('/api/v1/agents/{slug}/schedules', { params: { path: { slug } } })),
    create: (slug: string, body: CreateBody): Promise<ScheduleOut> =>
      unwrap(api.POST('/api/v1/agents/{slug}/schedules', { params: { path: { slug } }, body })),
    update: (slug: string, scheduleId: string, body: UpdateBody): Promise<ScheduleOut> =>
      unwrap(
        api.PATCH('/api/v1/agents/{slug}/schedules/{schedule_id}', {
          params: { path: item(slug, scheduleId) },
          body,
        }),
      ),
    remove: (slug: string, scheduleId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{slug}/schedules/{schedule_id}', {
          params: { path: item(slug, scheduleId) },
        }),
      ),
    runNow: (slug: string, scheduleId: string) =>
      unwrap(
        api.POST('/api/v1/agents/{slug}/schedules/{schedule_id}/runs', {
          params: { path: item(slug, scheduleId) },
        }),
      ),
    run: (slug: string, runId: string) =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs/{run_id}', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    attentionCount: async (): Promise<number | null> =>
      countOf(
        await unwrap(api.GET('/api/v1/agent-runs/attention', { params: { query: { limit: 1 } } })),
      ),
    skills: async (): Promise<SkillEntry[]> =>
      (await unwrap(api.GET('/api/v2/marketplace/skills'))).skills,
  }
}

export type BuilderSchedulesApi = ReturnType<typeof builderSchedulesApi>

const SCHEDULE_ERRORS: Readonly<Record<string, string>> = {
  invalid_name:
    'Give the schedule a name of up to 64 characters, on one line (e.g. Morning briefing).',
  invalid_schedule:
    'Cadence not recognized. Use "every 30m" / "every 2h", "daily 07:00" (comma-separate several times), or "cron 0 7 * * 1-5" — note the literal "cron " prefix. Times are in the schedule’s time zone, UTC when it has none.',
  invalid_timezone: 'That time zone is not recognized. Pick a name such as Europe/Prague.',
  invalid_prompt: 'Prompt is required — it is what the agent is asked to do on every run.',
  invalid_enabled: 'Enabled must be on or off.',
  schedule_name_taken: 'This agent already has a schedule with that name — pick another.',
  schedule_limit: 'This agent already has the maximum of 20 schedules — delete one first.',
  agent_not_found: 'This agent no longer exists on the server — reload the page.',
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function scheduleErrorMessage(failure: unknown): string {
  const detail = failure instanceof ApiError ? failure.detail : null
  if (isRecord(detail)) {
    const known = typeof detail.code === 'string' ? SCHEDULE_ERRORS[detail.code] : undefined
    if (known) return known
    if (typeof detail.message === 'string' && detail.message) return detail.message
  }
  if (failure instanceof Error && !(failure instanceof ApiError) && failure.message)
    return failure.message
  return 'Could not save the schedule — try again.'
}

export type SchedulesFailure = 'disabled' | 'error' | null

export function schedulesFailure(failure: unknown): SchedulesFailure {
  if (!failure) return null
  return failure instanceof ApiError && failure.status === 403 ? 'disabled' : 'error'
}

export interface SummaryInput {
  failure: SchedulesFailure
  rows: readonly AgentSchedule[] | null
  isNew: boolean
  suggested: boolean
  draft: boolean
}

export function scheduleSummary({ failure, rows, isNew, suggested, draft }: SummaryInput): string {
  if (isNew) return suggested ? '1 suggested' : 'None yet'
  if (failure === 'disabled') return 'Off for this instance'
  if (failure) return ''
  if (rows === null) return '…'
  if (!rows.length) return 'None yet'
  if (draft) return `${rows.length} · none run while draft`
  const on = rows.filter((row) => row.enabled).length
  const paused = rows.length - on
  return `${on} running${paused ? ` · ${paused} paused` : ''}`
}

export interface DispatchBadge {
  tone: StatusTone
  label: string
  title: string
}

export function dispatchBadge(row: Pick<AgentSchedule, 'last_status'>): DispatchBadge | null {
  const status = row.last_status
  if (!status) return null
  if (status === 'backlogged')
    return {
      tone: 'stuck',
      label: 'Still queued',
      title:
        'The previous run is still queued — no worker is picking up agent_response jobs. Ask an admin to check that a worker process is running.',
    }
  if (status === 'failed_enqueue')
    return {
      tone: 'failed',
      label: 'Could not queue',
      title: 'The last due tick could not queue a run — check the server logs.',
    }
  if (status === 'owner_deactivated')
    return {
      tone: 'stopped',
      label: 'Owner deactivated',
      title:
        "The schedule is not running because the agent owner's account is deactivated. An admin can reactivate the account or transfer the agent.",
    }
  return {
    tone: status === 'enqueued' ? 'running' : 'draft',
    label: status === 'enqueued' ? 'Queued' : status.replace(/_/g, ' '),
    title: 'The last due tick queued a run.',
  }
}

export function withOutcome(updated: ScheduleOut, previous: AgentSchedule): AgentSchedule {
  return {
    ...updated,
    last_run: previous.last_run,
    attention_count: previous.attention_count,
    run_count: previous.run_count,
  }
}

export function askedQuestion(row: AgentSchedule | undefined): string | null {
  const last = row?.last_run
  if (!last || last.status !== 'needs_input' || !last.attention_reason || last.acknowledged_at)
    return null
  return last.attention_reason
}

export const skillKey = (skill: SkillEntry): string =>
  `${skill.marketplace_id}/${skill.plugin_name}/${skill.skill_name}`

export function skillPromptFor(skill: SkillEntry): string {
  const label = skill.name || skill.skill_name
  const description = (skill.description ?? '').trim()
  return `Run the ${label} skill${description ? `: ${description}` : '.'}`
}

export function skillSplit(
  skills: readonly SkillEntry[],
  plugins: readonly string[],
): { own: SkillEntry[]; other: SkillEntry[] } {
  if (!plugins.length) return { own: [], other: [...skills] }
  const pluginOf = (skill: SkillEntry): string => `${skill.marketplace_id}/${skill.plugin_name}`
  const taken = new Set(skills.map(pluginOf))
  const own: SkillEntry[] = []
  const other: SkillEntry[] = []
  for (const skill of skills) {
    const plugin = pluginOf(skill)
    const listing = `curated-${plugin}`
    if (plugins.includes(plugin) || (!taken.has(listing) && plugins.includes(listing)))
      own.push(skill)
    else other.push(skill)
  }
  return { own, other }
}

export interface ScheduleDraft {
  editing: string | null
  name: string
  schedule: string
  prompt: string
  enabled: boolean
  skill: string
  timezone: string
  cadence: Cadence
}

export function blankDraft(timezone: string, now: Date): ScheduleDraft {
  const cadence = parseCadence('', !!timezone, now)
  return {
    editing: null,
    name: '',
    schedule: composeCadence(cadence, !!timezone, now) ?? '',
    prompt: '',
    enabled: true,
    skill: '',
    timezone,
    cadence,
  }
}

export function draftFrom(row: AgentSchedule, now: Date): ScheduleDraft {
  const timezone = row.timezone ?? ''
  return {
    editing: row.id,
    name: row.name,
    schedule: row.schedule,
    prompt: row.prompt,
    enabled: row.enabled,
    skill: '',
    timezone,
    cadence: parseCadence(row.schedule, !!timezone, now),
  }
}

export function isUntouched(draft: ScheduleDraft): boolean {
  return !draft.editing && !draft.timezone && !draft.name && !draft.prompt
}

export function withCadence(draft: ScheduleDraft, cadence: Cadence, now: Date): ScheduleDraft {
  return {
    ...draft,
    cadence,
    schedule:
      cadence.kind === 'custom'
        ? draft.schedule
        : (composeCadence(cadence, !!draft.timezone, now) ?? ''),
  }
}

export function draftProblem(draft: ScheduleDraft): string | null {
  if (draft.name.trim() && draft.schedule.trim() && draft.prompt.trim()) return null
  if (!draft.schedule.trim() && draft.cadence.kind !== 'custom')
    return cadenceProblem(draft.cadence) || 'Pick when it runs.'
  return 'Name, cadence and prompt are all required.'
}

export function createBody(draft: ScheduleDraft): CreateBody {
  return {
    name: draft.name.trim(),
    schedule: draft.schedule.trim(),
    prompt: draft.prompt.trim(),
    enabled: draft.enabled,
    ...(draft.timezone ? { timezone: draft.timezone } : {}),
  }
}

export function changedFields(draft: ScheduleDraft, original: AgentSchedule): UpdateBody {
  const next = createBody(draft)
  const timezone = draft.timezone || null
  return {
    ...(next.name !== original.name ? { name: next.name } : {}),
    ...(next.schedule !== original.schedule ? { schedule: next.schedule } : {}),
    ...(next.prompt !== original.prompt ? { prompt: next.prompt } : {}),
    ...(next.enabled !== original.enabled ? { enabled: next.enabled } : {}),
    ...(timezone !== (original.timezone ?? null) ? { timezone } : {}),
  }
}

export interface TemplateSchedule {
  name: string
  cadence: string
  zoned: { cadence: string; timezone: string } | null
  words: string
  prompt: string
}

export function templateSchedule(
  suggestion: SuggestedSchedule | null | undefined,
  agentName: string | null | undefined,
  zone: string,
  now: Date,
): TemplateSchedule | null {
  if (!suggestion?.cadence) return null
  const parsed = parseCadence(suggestion.cadence, true, now)
  const custom = parsed.kind === 'custom'
  const utc = custom ? null : composeCadence(parsed, false, now)
  const wall = custom ? null : composeCadence(parsed, true, now)
  return {
    name: (agentName || 'Scheduled run').slice(0, NAME_MAX),
    cadence: utc ?? suggestion.cadence,
    zoned: wall && zone ? { cadence: wall, timezone: zone } : null,
    words: utc ? `${cadenceWords(parsed)} (your time)` : suggestion.text || suggestion.cadence,
    prompt: suggestion.prompt || TEMPLATE_SCHEDULE_PROMPT,
  }
}

export function templateScheduleBodies(
  suggestion: TemplateSchedule,
): [CreateBody, ...CreateBody[]] {
  const base = { name: suggestion.name, prompt: suggestion.prompt, enabled: true }
  const utc = { ...base, schedule: suggestion.cadence }
  return suggestion.zoned
    ? [{ ...base, schedule: suggestion.zoned.cadence, timezone: suggestion.zoned.timezone }, utc]
    : [utc]
}

export function runNowFailure(
  failure: unknown,
  name: string,
): { text: string; kind: 'info' | 'error' } {
  if (failure instanceof ApiError && failure.status === 409)
    return { text: `${name} is already running.`, kind: 'info' }
  if (failure instanceof ApiError && failure.status === 501)
    return {
      text: 'Run now needs run history, which this deployment doesn’t keep. Ask an admin.',
      kind: 'info',
    }
  return { text: `Couldn’t start ${name} — try again.`, kind: 'error' }
}
