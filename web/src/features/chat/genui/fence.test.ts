import { describe, expect, it } from 'vitest'
import {
  answerPieces,
  fencedViewOf,
  hasOpenView,
  splitViews,
  viewKeyOf,
  viewShowsFigures,
} from './fence'
import { withPlainViews } from './plain'

const body = '{"blocks":[{"type":"note","text":"Hi"}]}'
const answer = `Lead.\n\n\`\`\`agnes-view\n${body}\n\`\`\`\n\nAfter.`

describe('view fences', () => {
  it('splits an answer into prose and views, a streaming view included', () => {
    expect(answerPieces(answer).map((piece) => piece.kind)).toEqual(['prose', 'view', 'prose'])
    const streaming = answerPieces('Lead.\n\n```agnes-view\n{"blocks": [')
    expect(streaming.map((piece) => piece.kind)).toEqual(['prose', 'view'])
    expect(streaming[1]?.text.startsWith('```agnes-view')).toBe(true)
    expect(answerPieces('Just prose.').map((piece) => piece.kind)).toEqual(['prose'])
    const trailer = `${answer.replace('After.', '')}\`\`\`next_actions\n- Next\n\`\`\``
    expect(answerPieces(trailer).map((piece) => piece.kind)).toEqual(['prose', 'view'])
    expect(answerPieces('Lead.\n\n```next_actions\n- half').map((piece) => piece.kind)).toEqual([
      'prose',
    ])
  })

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
