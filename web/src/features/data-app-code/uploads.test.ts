import { describe, expect, it } from 'vitest'
import { planUpload } from './uploads'

describe('planUpload', () => {
  it('skips node_modules, .git, .DS_Store and .env files and marks replacements', () => {
    const plan = planUpload(
      'public',
      [
        { path: 'kit/logo.png', size: 10 },
        { path: 'kit/.env', size: 5 },
        { path: 'kit/node_modules/x.js', size: 1 },
        { path: 'style.css', size: 3 },
      ],
      new Set(['public/style.css']),
      { file: 100, total: 1000, count: 10 },
    )
    expect(plan.rows.map((r) => [r.path, r.kind])).toEqual([
      ['public/kit/logo.png', 'new'],
      ['public/style.css', 'replaces'],
    ])
    expect(plan.skipped.map((s) => s.reason)).toEqual(['env', 'node_modules'])
  })

  it('skips what is over the limits', () => {
    const plan = planUpload(
      '',
      [
        { path: 'a', size: 60 },
        { path: 'b', size: 60 },
        { path: 'c', size: 200 },
      ],
      new Set(),
      { file: 100, total: 100, count: 10 },
    )
    expect(plan.rows.map((r) => r.path)).toEqual(['a'])
    expect(plan.skipped.map((s) => s.reason)).toEqual(['too_large', 'too_large'])
  })
})
