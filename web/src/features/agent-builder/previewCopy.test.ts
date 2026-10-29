import { describe, expect, it } from 'vitest'
import { activityTrail, errorCopy, sessionStartError } from './previewCopy'
import { runtimeFingerprint } from './useBuilderPreview'

const agent = {
  slug: 'helper',
  name: 'Helper',
  instructions: 'Be brief',
  tone: 'concise',
  greeting: 'Hi',
  knowledge: [],
  plugins: [],
}

describe('preview copy', () => {
  it('words engine errors for the owner and the recipient', () => {
    expect(errorCopy('', 'chat_disabled', 'The preview', undefined, false)).toMatch(
      /Your work is saved either way\.$/,
    )
    expect(errorCopy('', 'chat_disabled', 'The preview', undefined, true)).not.toMatch(
      /Your work is saved/,
    )
    expect(errorCopy('', 'rate_limited', 'The preview', { retry_after_seconds: 1 }, false)).toBe(
      'You are sending messages too quickly. Wait 1 second and try again.',
    )
    expect(errorCopy('{"detail":"boom"}', 'weird', 'The preview', undefined, false)).toBe(
      'The preview could not answer: boom (weird)',
    )
  })

  it('words a failed session start and the tool trail', () => {
    expect(sessionStartError(500, {}, 'The preview', false)).toBe(
      'Could not start a preview session (HTTP 500).',
    )
    expect(
      activityTrail([
        { id: '1', tool: 'mcp__agnes__query' },
        { id: '2', tool: 'mcp__agnes__query' },
        { id: '3', tool: 'Read' },
      ]),
    ).toBe('ran query ×2, Read')
  })

  it('marks the preview stale only for runtime fields', () => {
    const base = runtimeFingerprint(agent)
    expect(runtimeFingerprint({ ...agent })).toBe(base)
    expect(runtimeFingerprint({ ...agent, greeting: 'Hello' })).not.toBe(base)
  })
})
