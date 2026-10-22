import { describe, expect, it } from 'vitest'
import { MASKED } from './secretMask'
import { argsText, resultView } from './toolText'
import { stripTrailerFences } from './trailerFences'

describe('tool step text', () => {
  it('masks credentials in arguments, header maps and curl headers', () => {
    const args = argsText({
      headers: { Authorization: 'Bearer abc', Accept: 'json' },
      command: "curl -H 'X-Api-Key: s3cret' https://x",
    })
    expect(args).not.toContain('abc')
    expect(args).not.toContain('s3cret')
    expect(args).toContain(MASKED)
    expect(args).toContain('json')
  })

  it('previews a columns-and-rows result and a markdown table as a table', () => {
    expect(resultView({ columns: ['week', 'n'], rows: [['W1', 3]] })).toMatchObject({
      kind: 'table',
      markdown: '| week | n |\n| --- | --- |\n| W1 | 3 |',
    })
    expect(resultView('| a |\n|---|\n| 1 |').kind).toBe('table')
    expect(resultView('plain text')).toEqual({ kind: 'text', text: 'plain text' })
  })

  it('takes trailer fences out of the visible answer', () => {
    expect(stripTrailerFences('Answer.\n\n```next_actions\n- More\n```\n')).toBe('Answer.')
    expect(stripTrailerFences('Keep ```sources\nopen')).toBe('Keep ```sources\nopen')
  })
})
