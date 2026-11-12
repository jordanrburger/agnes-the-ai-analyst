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
  it('drops the owner-only reassurance for a recipient', () => {
    const owner = errorCopy('', 'chat_disabled', 'The preview', undefined, false)
    const recipient = errorCopy('', 'chat_disabled', 'The preview', undefined, true)
    expect(recipient).not.toBe(owner)
    expect(owner.startsWith(recipient.replace(/\.$/, ''))).toBe(true)
  })

  it('carries the engine detail and the retry delay through', () => {
    expect(
      errorCopy('', 'rate_limited', 'The preview', { retry_after_seconds: 7 }, false),
    ).toContain('7')
    const unwrapped = errorCopy('{"detail":"boom"}', 'weird', 'The preview', undefined, false)
    expect(unwrapped).toContain('boom')
    expect(unwrapped).not.toContain('{')
  })

  it('treats 401 and 403 alike and names other statuses', () => {
    expect(sessionStartError(401, {}, 'The preview', false)).toBe(
      sessionStartError(403, {}, 'The preview', false),
    )
    expect(sessionStartError(500, {}, 'The preview', false)).toContain('500')
  })

  it('counts repeated tools by their bare name', () => {
    const trail = activityTrail([
      { id: '1', tool: 'mcp__agnes__query' },
      { id: '2', tool: 'mcp__agnes__query' },
      { id: '3', tool: 'Read' },
    ])
    expect(trail).toContain('query ×2')
    expect(trail).not.toContain('mcp__')
  })

  it('marks the preview stale only for runtime fields', () => {
    const base = runtimeFingerprint(agent)
    expect(runtimeFingerprint({ ...agent })).toBe(base)
    expect(runtimeFingerprint({ ...agent, greeting: 'Hello' })).not.toBe(base)
  })
})
