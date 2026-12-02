import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  askedQuestion,
  blankDraft,
  changedFields,
  draftFrom,
  draftProblem,
  runNowFailure,
  scheduleErrorMessage,
  skillPromptFor,
  skillSplit,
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
  it('explains why Run now did not start', () => {
    expect(runNowFailure(failure(409, null), 'Digest').text).toBe('Digest is already running.')
    expect(runNowFailure(failure(501, null), 'Digest').text).toMatch(/run history/)
    expect(runNowFailure(new Error('x'), 'Digest')).toEqual({
      text: 'Couldn’t start Digest — try again.',
      kind: 'error',
    })
  })
})
