import { describe, expect, it } from 'vitest'
import { MAX_BLOCKS, parseView } from './schema'

const view = (blocks: unknown[], extra: Record<string, unknown> = {}) =>
  JSON.stringify({ title: 'Week', blocks, ...extra })

describe('parseView', () => {
  it('reads a valid view and gives checklist items and compare options ids', () => {
    const parsed = parseView(
      view([
        { type: 'checklist', items: [{ label: 'Draft' }, { label: 'Send', done: true }] },
        {
          type: 'compare',
          options: [{ name: 'A' }, { name: 'B', recommended: true }],
          choose: { label: 'Go with {choice}', prompt: 'Use {choice}' },
        },
      ]),
    )
    expect(parsed?.dropped).toBe(0)
    const [checklist, compare] = parsed?.view.blocks ?? []
    expect(checklist).toMatchObject({
      type: 'checklist',
      items: [{ id: 'item1' }, { id: 'item2', done: true }],
    })
    expect(checklist && 'id' in checklist && checklist.id).toBeTruthy()
    expect(compare).toMatchObject({ options: [{ id: 'option1' }, { id: 'option2' }] })
  })

  it('drops invalid blocks and counts them, keeping the rest', () => {
    const parsed = parseView(
      view([
        { type: 'metrics', items: 'not a list' },
        { type: 'note', text: 'Health comes from the CRM.' },
        { type: 'mystery', text: 'x' },
      ]),
    )
    expect(parsed?.view.blocks).toEqual([{ type: 'note', text: 'Health comes from the CRM.' }])
    expect(parsed?.dropped).toBe(2)
  })

  it('leaves out a block with nothing in it without calling it broken', () => {
    const parsed = parseView(
      view([
        { type: 'chart', kind: 'bar', x: 'day', series: ['orders'], data: [] },
        { type: 'checklist', items: [] },
        { type: 'note', text: 'Nothing matched last week.' },
      ]),
    )
    expect(parsed?.view.blocks).toEqual([{ type: 'note', text: 'Nothing matched last week.' }])
    expect(parsed?.dropped).toBe(0)
    const allEmpty = parseView(
      view([{ type: 'chart', kind: 'bar', x: 'day', series: ['orders'], data: [] }]),
    )
    expect(allEmpty?.view.blocks).toHaveLength(1)
    expect(allEmpty?.view.blocks[0]?.type).toBe('note')
    expect(parseView(view([{ type: 'list', items: [] }]))?.view.blocks[0]?.type).toBe('list')
    const nested = parseView(
      view([
        {
          type: 'section',
          title: 'Trend',
          blocks: [{ type: 'chart', kind: 'bar', x: 'day', series: ['n'], data: [] }],
        },
      ]),
    )
    expect(nested?.dropped).toBe(0)
    expect(nested?.view.blocks[0]?.type).toBe('note')
  })

  it('refuses unsafe links and javascript urls', () => {
    const parsed = parseView(
      view([
        { type: 'actions', items: [{ kind: 'open', label: 'Bad', href: 'javascript:alert(1)' }] },
        { type: 'actions', items: [{ kind: 'open', label: 'Proto', href: '//evil.example' }] },
        { type: 'actions', items: [{ kind: 'open', label: 'Slash', href: '/\\evil.example' }] },
        { type: 'actions', items: [{ kind: 'open', label: 'Agents', href: '/agents' }] },
      ]),
    )
    expect(parsed?.view.blocks).toHaveLength(1)
    expect(parsed?.dropped).toBe(3)
  })

  it('returns null for broken JSON, an empty view or a view of only bad blocks', () => {
    expect(parseView('{"blocks": [')).toBeNull()
    expect(parseView(view([]))).toBeNull()
    expect(parseView(view([{ type: 'table', columns: [] }]))).toBeNull()
  })

  it('strips unknown fields instead of failing the block', () => {
    const parsed = parseView(view([{ type: 'note', text: 'Hi', html: '<b>x</b>', onClick: 'x' }]))
    expect(parsed?.view.blocks[0]).toEqual({ type: 'note', text: 'Hi' })
  })

  it('caps nesting depth and block count', () => {
    const tooDeep = { type: 'section', title: 'c', blocks: [{ type: 'note', text: 'deep' }] }
    const deep = {
      type: 'section',
      title: 'a',
      blocks: [{ type: 'section', title: 'b', blocks: [{ type: 'note', text: 'kept' }, tooDeep] }],
    }
    const parsed = parseView(view([deep]))
    expect(parsed?.dropped).toBe(1)
    expect(JSON.stringify(parsed?.view)).toContain('kept')
    expect(JSON.stringify(parsed?.view)).not.toContain('deep')
    const many = Array.from({ length: MAX_BLOCKS + 1 }, () => ({ type: 'note', text: 'x' }))
    expect(parseView(view(many))).toBeNull()
  })

  it('needs a field and two options for a segmented control', () => {
    const parsed = parseView(
      view([
        {
          type: 'control',
          id: 'region',
          label: 'Region',
          kind: 'segmented',
          options: [{ label: 'A', value: 'A' }],
        },
        { type: 'control', id: 'q', label: 'Search', kind: 'search' },
      ]),
    )
    expect(parsed?.view.blocks.map((b) => b.type)).toEqual(['control'])
    expect(parsed?.dropped).toBe(1)
  })

  it('rejects a table whose column keys repeat', () => {
    expect(
      parseView(view([{ type: 'table', columns: [{ key: 'a' }, { key: 'a' }], rows: [] }])),
    ).toBeNull()
  })
  it('keeps two blocks from sharing one id', () => {
    const parsed = parseView(
      view([
        { type: 'checklist', id: 'x', items: [{ label: 'A' }] },
        { type: 'checklist', id: 'x', items: [{ label: 'B' }] },
      ]),
    )
    const ids = parsed?.view.blocks.map((block) => ('id' in block ? block.id : ''))
    expect(new Set(ids).size).toBe(2)
  })
})
