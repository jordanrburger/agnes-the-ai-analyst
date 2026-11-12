import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { parseDraft } from './drafts'
import {
  DEFAULT_FLOORS,
  canPublish,
  fillFromFrontmatter,
  makeDraft,
  nameState,
  progress,
  publishBlocker,
  slugFromFilename,
  type Draft,
  type Subject,
} from './model'
import { errMessage, problemsFrom } from './problems'

const subject = (patch: Partial<Draft>, type: Subject['type'] = 'skill'): Subject => ({
  type,
  draft: { ...makeDraft(), ...patch },
  floors: DEFAULT_FLOORS,
  bundle: null,
})

const ready = {
  name: 'revenue-recipe',
  description: 'Use when someone asks for last quarter revenue split by region and segment.',
  body: 'x'.repeat(200),
}

describe('save gate', () => {
  it('names what is missing, the name last', () => {
    expect(publishBlocker(subject({ description: 'short', body: 'x'.repeat(50) }))).toBe(
      '60 characters of the description (you have 5), 200 characters of the instructions (you have 50) and a name',
    )
    expect(canPublish(subject(ready))).toBe(true)
  })

  it('wants Library items or a zip for a plugin', () => {
    const plugin = subject({ ...ready, body: '' }, 'plugin')
    expect(publishBlocker(plugin)).toBe('at least one item from your Library')
    expect(publishBlocker({ ...plugin, draft: { ...plugin.draft, plugin_source: 'upload' } })).toBe(
      'a .zip to upload',
    )
  })

  it('reports progress against the required slots only', () => {
    expect(progress(subject(ready), { kind: 'form' })).toMatchObject({
      done: true,
      lead: 'Ready',
      text: 'you could still add a category',
    })
    expect(progress(subject({}), { kind: 'form' }).lead).toBe('0 of 4')
  })

  it('checks the name shape', () => {
    expect(nameState('skill', 'Bad Name', false)).toMatchObject({ ok: false, error: true })
    expect(nameState('skill', 'good-name', true).message).toBe('')
  })
})

describe('files', () => {
  it('fills only blank fields from frontmatter', () => {
    const text = '---\nname: from-file\ndescription: "From the file"\ncategory: finance\n---\nbody'
    const { draft, filled } = fillFromFrontmatter({ ...makeDraft(), name: 'mine' }, text, [
      'Finance',
    ])
    expect(draft).toMatchObject({ name: 'mine', description: 'From the file', category: 'Finance' })
    expect(filled).toEqual(['description', 'category'])
    expect(slugFromFilename('My Runbook (v2).md')).toBe('my-runbook-v2')
  })

  it('reads a draft the skill-only builder wrote', () => {
    expect(parseDraft({ name: 'old', skill_md: 'legacy body', access: 'weird' })).toMatchObject({
      name: 'old',
      body: 'legacy body',
      access: 'private',
      components: [],
    })
  })
})

describe('refusals', () => {
  it('maps store codes and compose details to sentences', () => {
    expect(errMessage('conflict_owner_name', 409)).toMatch(/already have an item/)
    expect(errMessage({ code: 'too_many_components', limit: 25, given: 30 }, 400)).toBe(
      'A plugin can hold at most 25 items — this one has 30.',
    )
  })

  it('attributes blocking guardrail issues to fields and skips advisory phases', () => {
    const error = new ApiError('refused', 422, [], {
      checks: {
        content: {
          status: 'fail',
          issues: [
            { code: 'body_too_short', hint: 'The body is too short. Re-upload the ZIP.' },
            { code: 'description_too_short', file: '<submission>', hint: 'Too short.' },
          ],
        },
        quality: { status: 'warn', issues: [{ code: 'tone', hint: 'Advisory.' }] },
      },
    })
    expect(problemsFrom(error, false)).toEqual([
      { field: 'body', text: 'The body is too short.', detail: 'The body is too short.' },
      { field: 'description', text: 'Too short.', detail: 'Too short.' },
    ])
  })
})
