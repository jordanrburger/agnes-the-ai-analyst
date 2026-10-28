import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import type { DryRun } from './api'
import { blockedEntity, humanizeName, reviewRejection, uploadError } from './model'

const run = (overrides: Partial<DryRun>): DryRun => ({
  inline_checks: {},
  llm_error: false,
  would_publish: false,
  ...overrides,
})

describe('humanizeName', () => {
  it('title-cases tokens and keeps the configured acronyms', () => {
    expect(humanizeName('my-api-tool', { api: 'API' })).toBe('My API Tool')
  })
})

describe('uploadError', () => {
  it('lists what a validation failure found', () => {
    const error = new ApiError('Unprocessable', 422, [], {
      code: 'validation_failed',
      checks: { content: { issues: [{ field: 'description', code: 'too_short' }] } },
    })
    const message = uploadError(error)
    expect(message).toMatch(/^Bundle needs fixing/)
    expect(message).toMatch(/Nothing was uploaded\.$/)
  })

  it('reports a quota block with its counts', () => {
    const error = new ApiError('Too many', 429, [], {
      code: 'quota_exceeded',
      blocked_in_last_24h: 5,
      limit: 5,
    })
    expect(uploadError(error)).toMatch(/\(5\/5\)/)
  })

  it('shows an unknown string detail raw', () => {
    expect(uploadError(new ApiError('Bad', 400, [], 'something odd'))).toBe(
      'Upload failed: something odd',
    )
  })
})

describe('blockedEntity', () => {
  it('returns the entity of a legacy submission_blocked answer', () => {
    const error = new ApiError('Blocked', 400, [], { code: 'submission_blocked', entity_id: 'e-1' })
    expect(blockedEntity(error)).toBe('e-1')
    expect(blockedEntity(new ApiError('Bad', 400, [], { code: 'validation_failed' }))).toBeNull()
  })
})

describe('reviewRejection', () => {
  it('lets the upload go ahead unless the review genuinely rejected it', () => {
    expect(reviewRejection(run({ llm_safe: true }))).toBeNull()
    expect(reviewRejection(run({ llm_safe: false, llm_error: true }))).toBeNull()
  })

  it('explains a rejection from its findings, then its issues, then its summary', () => {
    expect(
      reviewRejection(
        run({
          llm_safe: false,
          llm_findings: { findings: [{ explanation: 'Leaks a key', fix_hint: 'Remove it' }] },
        }),
      ),
    ).toBe('AI review failed: Leaks a key — Remove it')
    expect(
      reviewRejection(
        run({ llm_safe: false, llm_findings: { content_quality: { issues: ['Vague'] } } }),
      ),
    ).toBe('AI review failed: Vague')
    expect(reviewRejection(run({ llm_safe: false, llm_findings: { summary: 'Unsafe' } }))).toBe(
      'AI review failed: Unsafe',
    )
    expect(reviewRejection(run({ llm_safe: false }))).toBe('AI review did not pass.')
  })

  it('names the blocking gate and lets a bundle blocked only on size go to the admin queue', () => {
    const gated = (blocked_by: string[]) =>
      reviewRejection(
        run({
          llm_safe: false,
          llm_findings: {
            blocked_by,
            findings: [{ explanation: 'Could not see the tail', unseen_content: true }],
            content_quality: { issues: [{ issue: 'Vague', hint: 'Use when X' }] },
          },
        }),
      )
    expect(gated(['size'])).toBeNull()
    expect(gated(['size', 'content_quality'])).toBe(
      'Content-quality check failed: Vague — Use when X',
    )
  })
})
