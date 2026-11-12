import { describe, expect, it } from 'vitest'
import {
  createdName,
  draftValues,
  filledPayload,
  lintFindings,
  missingRequired,
  studioMode,
  type StudioDomainDetail,
} from './model'
import { applyFrame, isTerminalFrame } from './useStudioAssistant'

const domain = (over: Partial<StudioDomainDetail> = {}): StudioDomainDetail => ({
  slug: 'data-package',
  title: 'Data Package Builder',
  subtitle: 'Assemble a bundle.',
  profile: 'data-package-builder',
  endpoint: '/api/admin/data-packages',
  submit_directly: false,
  fields: [
    { key: 'name', label: 'Name', type: 'text', placeholder: '', required: true, options: [] },
    { key: 'slug', label: 'Slug', type: 'text', placeholder: '', required: true, options: [] },
    {
      key: 'description',
      label: 'Description',
      type: 'textarea',
      placeholder: '',
      required: false,
      options: [],
    },
  ],
  ...over,
})

describe('studio builder model', () => {
  it('routes the action by authority and domain', () => {
    expect(studioMode(domain(), true)).toBe('create')
    expect(studioMode(domain(), false)).toBe('suggest')
    expect(studioMode(domain({ submit_directly: true }), false)).toBe('publish')
  })

  it('names missing required fields and sends only filled ones', () => {
    expect(missingRequired(domain(), { name: ' x ' })).toEqual(['Slug'])
    expect(filledPayload(domain(), { name: ' Finance ', slug: 'fin', description: ' ' })).toEqual({
      name: 'Finance',
      slug: 'fin',
    })
  })

  it('starts every select on its first option, as the native select did', () => {
    const mcp = domain({
      fields: [
        { key: 'name', label: 'Name', type: 'text', placeholder: '', required: true, options: [] },
        {
          key: 'transport',
          label: 'Transport',
          type: 'select',
          placeholder: '',
          required: true,
          options: ['http', 'sse', 'stdio'],
        },
      ],
    })
    expect(missingRequired(mcp, draftValues(mcp, { name: 'Linear' }))).toEqual([])
    expect(draftValues(mcp, { transport: 'sse' }).transport).toBe('sse')
  })

  it('names what was created the way the Jinja page did', () => {
    expect(createdName({ id: 'p1' }, {})).toBe('p1')
    expect(createdName({ outcome: 'applied', model: { slug: 'orders' } }, {})).toBe('orders')
    expect(createdName(null, { slug: 'fin', name: 'Finance' })).toBe('fin')
  })

  it('reads advisory lint findings from a dry run', () => {
    const findings = [{ severity: 'warn', message: 'Short description', doc_url: null }]
    expect(lintFindings({ lint: { findings } })).toEqual(findings)
    expect(lintFindings({ would_publish: true })).toEqual([])
  })

  it('collects streamed tokens into one reply when the turn is done', () => {
    let reply = ''
    const partials: string[] = []
    const turn = {
      text: '',
      last: '',
      stream: (text: string) => partials.push(text),
      resolve: (r: { reply: string }) => (reply = r.reply),
      reject: () => undefined,
    }
    expect(applyFrame(turn, JSON.stringify({ type: 'token', text: 'Hello ' }))).toBe(false)
    expect(applyFrame(turn, JSON.stringify({ type: 'token', text: 'there' }))).toBe(false)
    expect(applyFrame(turn, JSON.stringify({ type: 'done' }))).toBe(true)
    expect(reply).toBe('Hello there')
    expect(partials).toEqual(['Hello ', 'Hello there'])
  })
})

describe('studio assistant frames', () => {
  it('treats done, cancelled and error as the end of a turn', () => {
    expect(isTerminalFrame(JSON.stringify({ type: 'cancelled' }))).toBe(true)
    expect(isTerminalFrame(JSON.stringify({ type: 'token', text: 'x' }))).toBe(false)
  })
})
