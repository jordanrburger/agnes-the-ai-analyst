import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  askedQuestion,
  blankDraft,
  changedFields,
  dispatchBadge,
  draftFrom,
  draftProblem,
  runNowFailure,
  scheduleErrorMessage,
  scheduleSummary,
  skillPromptFor,
  skillSplit,
  templateSchedule,
  templateScheduleBodies,
  type AgentSchedule,
  type SkillEntry,
} from './schedules'

const NOW = new Date('2026-01-15T12:00:00Z')
const row = (fields: Partial<AgentSchedule> = {}): AgentSchedule => ({
  id: 's1',
  agent_id: 'a1',
  name: 'Morning briefing',
  schedule: 'daily 07:00',
  prompt: 'Brief me.',
  enabled: true,
  timezone: 'Europe/Prague',
  attention_count: 0,
  run_count: 0,
  ...fields,
})
const failure = (status: number, detail: unknown) => new ApiError('x', status, [], detail)

describe('scheduleSummary', () => {
  const base = { failure: null, rows: [], isNew: false, suggested: false, draft: false }
  it('says each state the way the Jinja page did', () => {
    expect(scheduleSummary({ ...base, isNew: true, suggested: true })).toBe('1 suggested')
    expect(scheduleSummary({ ...base, isNew: true })).toBe('None yet')
    expect(scheduleSummary({ ...base, failure: 'disabled' })).toBe('Off for this instance')
    expect(scheduleSummary({ ...base, failure: 'error' })).toBe('')
    expect(scheduleSummary({ ...base, rows: null })).toBe('…')
    expect(scheduleSummary(base)).toBe('None yet')
    const rows = [row(), row({ id: 's2', enabled: false })]
    expect(scheduleSummary({ ...base, rows, draft: true })).toBe('2 · none run while draft')
    expect(scheduleSummary({ ...base, rows })).toBe('1 running · 1 paused')
    expect(scheduleSummary({ ...base, rows: [row()] })).toBe('1 running')
  })
})

describe('scheduleErrorMessage', () => {
  it('maps server codes, then the server message, then a fallback', () => {
    expect(scheduleErrorMessage(failure(400, { code: 'schedule_limit', message: 'm' }))).toBe(
      'This agent already has the maximum of 20 schedules — delete one first.',
    )
    expect(scheduleErrorMessage(failure(400, { code: 'other', message: 'Server says' }))).toBe(
      'Server says',
    )
    expect(scheduleErrorMessage(failure(500, null))).toBe(
      'Could not save the schedule — try again.',
    )
  })
})

describe('the schedule form', () => {
  it('sends only what changed when editing', () => {
    const original = row()
    const draft = { ...draftFrom(original, NOW), prompt: 'Brief me twice.' }
    expect(changedFields(draft, original)).toEqual({ prompt: 'Brief me twice.' })
    expect(changedFields(draftFrom(original, NOW), original)).toEqual({})
    expect(changedFields({ ...draftFrom(original, NOW), timezone: '' }, original)).toEqual({
      timezone: null,
    })
  })

  it('says what is missing', () => {
    const blank = blankDraft('Europe/Prague', NOW)
    expect(blank.schedule).toBe('daily 09:00')
    expect(draftProblem(blank)).toBe('Name, cadence and prompt are all required.')
    expect(
      draftProblem({
        ...blank,
        name: 'n',
        prompt: 'p',
        schedule: '',
        cadence: { ...blank.cadence, kind: 'days', days: [] },
      }),
    ).toBe('Pick at least one day.')
    expect(draftProblem({ ...blank, name: 'n', prompt: 'p' })).toBeNull()
  })

  it('shows the question a last run asked until it is acknowledged', () => {
    const run = {
      id: 'r1',
      status: 'needs_input',
      attention_reason: 'Which region?',
      needs_attention: true,
      asks_owner: true,
    }
    expect(askedQuestion(row({ last_run: run }))).toBe('Which region?')
    expect(
      askedQuestion(row({ last_run: { ...run, acknowledged_at: '2026-01-15T10:00:00Z' } })),
    ).toBeNull()
  })
})

describe('skills', () => {
  const skill = (plugin: string, fields: Partial<SkillEntry> = {}): SkillEntry => ({
    body: '',
    marketplace_id: 'm',
    name: 'Digest',
    plugin_name: plugin,
    skill_name: 'digest',
    ...fields,
  })

  it('splits the agent’s own plugins from the rest', () => {
    const own = skill('sales')
    const other = skill('ops')
    expect(skillSplit([own, other], ['curated-m/sales'])).toEqual({ own: [own], other: [other] })
    expect(skillSplit([own, other], ['m/sales'])).toEqual({ own: [own], other: [other] })
    const twin = skill('sales', { marketplace_id: 'curated-m' })
    expect(skillSplit([own, twin], ['curated-m/sales'])).toEqual({ own: [twin], other: [own] })
    expect(skillSplit([own, other], [])).toEqual({ own: [], other: [own, other] })
  })

  it('drafts the prompt from the skill', () => {
    expect(skillPromptFor(skill('sales', { description: 'Sum up the week' }))).toBe(
      'Run the Digest skill: Sum up the week',
    )
    expect(skillPromptFor(skill('sales', { name: '' }))).toBe('Run the digest skill.')
  })
})

describe('row words', () => {
  it('names the dispatch state when there is no run yet', () => {
    expect(dispatchBadge({ last_status: 'backlogged' })?.label).toBe('Still queued')
    expect(dispatchBadge({ last_status: 'failed_enqueue' })?.label).toBe('Could not queue')
    expect(dispatchBadge({ last_status: 'enqueued' })?.label).toBe('Queued')
    expect(dispatchBadge({ last_status: null })).toBeNull()
  })

  it('explains why Run now did not start', () => {
    expect(runNowFailure(failure(409, null), 'Digest').text).toBe('Digest is already running.')
    expect(runNowFailure(failure(501, null), 'Digest').text).toMatch(/run history/)
    expect(runNowFailure(new Error('x'), 'Digest')).toEqual({
      text: 'Couldn’t start Digest — try again.',
      kind: 'error',
    })
  })
})

describe('templateSchedule', () => {
  it('turns a template suggestion into a schedule to create', () => {
    const made = templateSchedule(
      { cadence: 'daily 08:00', prompt: '', text: 'Every morning' },
      'Revenue',
      'Europe/Prague',
      NOW,
    )
    expect(made).toMatchObject({
      name: 'Revenue',
      prompt: 'Run your usual check and report what you find.',
    })
    expect(made?.words).toMatch(/\(your time\)$/)
    expect(made?.zoned).toEqual({ cadence: 'daily 08:00', timezone: 'Europe/Prague' })
    expect(made && templateScheduleBodies(made).map((body) => body.timezone)).toEqual([
      'Europe/Prague',
      undefined,
    ])
    expect(
      templateSchedule(
        { cadence: 'every 30m', prompt: 'p', text: 'Every half hour' },
        null,
        '',
        NOW,
      ),
    ).toMatchObject({ name: 'Scheduled run', cadence: 'every 30m', words: 'Every half hour' })
    expect(templateSchedule(null, 'x', '', NOW)).toBeNull()
  })
})
