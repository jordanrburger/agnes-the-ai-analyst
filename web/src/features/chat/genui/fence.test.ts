import { describe, expect, it } from 'vitest'
import { fencedViewOf, hasOpenView, splitViews, viewKeyOf, viewShowsFigures } from './fence'
import { withPlainViews } from './plain'

const body = '{"blocks":[{"type":"note","text":"Hi"}]}'
const answer = `Lead.\n\n\`\`\`agnes-view\n${body}\n\`\`\`\n\nAfter.`

describe('view fences', () => {
  it('knows when a drawn view shows figures', () => {
    const metrics = '{"blocks":[{"type":"metrics","items":[{"label":"Revenue","value":1}]}]}'
    expect(viewShowsFigures(`Lead.\n\n\`\`\`agnes-view\n${metrics}\n\`\`\``)).toBe(true)
    expect(viewShowsFigures(answer)).toBe(false)
    expect(viewShowsFigures('Lead.\n\n```agnes-view\n{"blocks": [')).toBe(false)
    expect(viewShowsFigures('Lead.\n\n```agnes-view\n{"blocks": "not a list"}\n```')).toBe(false)
  })

  it('splits text around a view', () => {
    expect(splitViews(answer)).toEqual([
      { kind: 'text', text: 'Lead.\n\n' },
      { kind: 'view', source: body },
      { kind: 'text', text: '\n\nAfter.' },
    ])
  })

  it('reads a sealed block and spots one still streaming', () => {
    expect(fencedViewOf(`\`\`\`agnes-view\n${body}\n\`\`\``)).toBe(body)
    expect(hasOpenView('Lead.\n\n```agnes-view\n{"blocks": [')).toBe(true)
    expect(hasOpenView(answer)).toBe(false)
  })

  it('keys a view by its content', () => {
    expect(viewKeyOf(body)).toBe(viewKeyOf(body))
    expect(viewKeyOf(body)).not.toBe(viewKeyOf(`${body} `))
  })

  it('copies a view as readable text, not JSON', () => {
    const copied = withPlainViews(answer)
    expect(copied).toContain('Hi')
    expect(copied).not.toContain('"type"')
  })
})
