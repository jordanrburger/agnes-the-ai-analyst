import { render } from '@testing-library/react'
import { TooltipProvider } from '@keboola/design'
import { describe, expect, it } from 'vitest'
import { EDITOR_ACTIONS, type EditorActionId, editFor, markableLines } from './editorEdits'
import { IssueMarkdown } from './IssueMarkdown'

function edit(id: EditorActionId, doc: string, from: number, to: number) {
  const action = EDITOR_ACTIONS.find((a) => a.id === id)
  if (!action) throw new Error(id)
  return editFor(action, doc, from, to)
}

function applied(id: EditorActionId, doc: string, from: number, to: number) {
  const e = edit(id, doc, from, to)
  const after = doc.slice(0, e.from) + e.insert + doc.slice(e.to)
  return { after, selected: after.slice(e.selFrom, e.selTo) }
}

function rendered(body: string) {
  return render(
    <TooltipProvider>
      <IssueMarkdown>{body}</IssueMarkdown>
    </TooltipProvider>,
  ).container
}

function count(container: HTMLElement, tag: string) {
  return container.querySelectorAll(tag).length
}

describe('the toolbar actions', () => {
  it('are the eight buttons in order, with shortcuts for bold, italic and link only', () => {
    expect(EDITOR_ACTIONS.map((a) => a.id)).toEqual([
      'bold',
      'italic',
      'code',
      'link',
      'bullet',
      'number',
      'quote',
      'fence',
    ])
    expect(EDITOR_ACTIONS.filter((a) => a.key).map((a) => a.key)).toEqual(['b', 'i', 'k'])
  })
})

describe('inline marks', () => {
  it.each([
    ['bold', '**'],
    ['italic', '*'],
    ['code', '`'],
  ] as const)('%s wraps the selection and keeps it selected', (id, marker) => {
    const { after, selected } = applied(id, 'make this bold', 5, 9)
    expect(after).toBe(`make ${marker}this${marker} bold`)
    expect(selected).toBe('this')
  })

  it.each(EDITOR_ACTIONS.map((a) => a.id))(
    '%s with no selection leaves a selected sample',
    (id) => {
      const { after, selected } = applied(id, '', 0, 0)
      expect(after).not.toBe('')
      expect(selected).not.toBe('')
      expect(after).toContain(selected)
    },
  )

  it('link puts the selection on the destination', () => {
    expect(applied('link', 'see the docs', 8, 12)).toEqual({
      after: 'see the [docs](url)',
      selected: 'url',
    })
  })

  it.each([
    ['bold', 'strong'],
    ['italic', 'em'],
    ['code', 'code'],
    ['link', 'a'],
  ] as const)('%s keeps whitespace at the selection edges outside the marks', (id, tag) => {
    for (const [doc, from, to] of [
      ['make this bold', 5, 10],
      ['make this bold', 4, 9],
      ['one line\nnext', 0, 9],
    ] as const) {
      const { after, selected } = applied(id, doc, from, to)
      expect(count(rendered(after), tag), after).toBeGreaterThan(0)
      expect(selected.trim()).toBe(selected)
      expect(after.replace(/\*|`|\[|\]\(url\)/g, '')).toBe(doc)
    }
  })

  it.each([
    ['bold', 'make **this** bold', 7, 11, 'make this bold'],
    ['bold', 'make **this** bold', 5, 13, 'make this bold'],
    ['italic', 'make *this* bold', 6, 10, 'make this bold'],
    ['code', 'make `this` bold', 6, 10, 'make this bold'],
    ['bold', '***x***', 3, 4, '*x*'],
    ['italic', '***x***', 3, 4, '**x**'],
    ['italic', '**x**', 2, 3, '***x***'],
    ['bold', '*x*', 1, 2, '***x***'],
  ] as const)('%s pressed again on %j takes its mark back off', (id, doc, from, to, expected) => {
    const { after, selected } = applied(id, doc, from, to)
    expect(after).toBe(expected)
    expect(['x', 'this']).toContain(selected)
  })

  it.each([
    [0, 15],
    [2, 13],
  ])('does not unwrap a selection spanning two marks (%i-%i)', (from, to) => {
    const { after } = applied('bold', '**a** and **b**', from, to)
    expect(after).not.toBe('a** and **b')
    expect(rendered(after).textContent).not.toContain('*')
  })

  it('bold twice on an empty box leaves the sample plain', () => {
    const { after } = applied('bold', '', 0, 0)
    const e = edit('bold', after, 2, 11)
    expect(after.slice(0, e.from) + e.insert + after.slice(e.to)).toBe('bold text')
  })
})

describe('inline marks over several lines', () => {
  it.each([
    ['- a\n- b', 0, 7, '- **a**\n- **b**'],
    ['1. a\n2. b', 0, 9, '1. **a**\n2. **b**'],
    ['- [ ] a\n- [x] b', 0, 15, '- [ ] **a**\n- [x] **b**'],
    ['> q1\n> q2', 0, 9, '> **q1**\n> **q2**'],
    ['a\n\nb', 0, 4, '**a**\n\n**b**'],
    ['x one\ntwo y', 2, 9, 'x **one**\n**two** y'],
    ['  - a\n  - b', 0, 11, '  - **a**\n  - **b**'],
  ])('go round each line of %j', (doc, from, to, expected) => {
    const { after } = applied('bold', doc, from, to)
    expect(after).toBe(expected)
    expect(count(rendered(after), 'strong')).toBe(2)
  })

  it.each([
    ['intro\n```\ncode\n```\nend', '**intro**\n```\ncode\n```\n**end**'],
    ['intro\n~~~\n```\n~~~\nend', '**intro**\n~~~\n```\n~~~\n**end**'],
    ['# Title\nbody', '# **Title**\n**body**'],
    ['above\n---\nbelow', '**above**\n---\n**below**'],
    ['| a | b |\n|---|---|\n| 1 | 2 |\nafter', '| a | b |\n|---|---|\n| 1 | 2 |\n**after**'],
    ['intro\n````\n```\nx\n```\n````\nend', '**intro**\n````\n```\nx\n```\n````\n**end**'],
    ['| not a table\nnext', '**| not a table**\n**next**'],
    ['```\n> ```\ncode\n```\nend', '```\n> ```\ncode\n```\n**end**'],
    ['above\n- - -\nbelow', '**above**\n- - -\n**below**'],
    ['- item\n  ```\n  code\n  ```\nend', '- **item**\n  ```\n  code\n  ```\n**end**'],
    ['> q\n> ```\n> code\n> ```\nend', '> **q**\n> ```\n> code\n> ```\n**end**'],
  ])('leave the block structure of %j alone', (doc, expected) => {
    const { after } = applied('bold', doc, 0, doc.length)
    expect(after).toBe(expected)
    expect(rendered(after).textContent).not.toContain('*')
  })

  it('change nothing inside a code block', () => {
    const doc = '```\none\ntwo\n```'
    expect(applied('bold', doc, 4, 11).after).toBe(doc)
  })

  it.each([
    ['bold', 'one\ntwo'],
    ['italic', '- one\n- two'],
    ['code', '> one\n>\n> two'],
    ['bold', '# Title\n```\nx\n```\nbody'],
  ] as const)('%s pressed again over %j comes back off', (id, doc) => {
    const once = applied(id, doc, 0, doc.length).after
    expect(applied(id, once, 0, once.length).after).toBe(doc)
  })
})

describe('line prefixes', () => {
  it('prefix every line the selection touches', () => {
    expect(applied('bullet', 'one\ntwo\nthree', 0, 13).after).toBe('- one\n- two\n- three')
  })

  it('number the lines rather than repeating one number', () => {
    expect(applied('number', 'one\ntwo\nthree', 0, 13).after).toBe('1. one\n2. two\n3. three')
  })

  it('come back off when pressed again', () => {
    expect(applied('bullet', '- one\n- two', 0, 11).after).toBe('one\ntwo')
    expect(applied('number', '1. one\n2. two', 0, 13).after).toBe('one\ntwo')
  })

  it('prefix a partly selected line whole', () => {
    expect(applied('bullet', 'one\ntwo', 1, 1).after).toBe('- one\ntwo')
  })

  it.each(['bullet', 'number', 'quote'] as const)(
    '%s at the start of a document opening with a newline never runs backwards',
    (id) => {
      const e = edit(id, '\nsecond line', 0, 0)
      expect(e.from).toBeLessThanOrEqual(e.to)
      expect(e.selFrom).toBeLessThanOrEqual(e.selTo)
    },
  )

  it('toggle off a list that ends with Enter', () => {
    expect(applied('bullet', '- one\n- two\n', 0, 12).after).toBe('one\ntwo\n')
  })

  it('give a blank line no marker and no number', () => {
    expect(applied('bullet', 'one\n\ntwo', 0, 8).after).toBe('- one\n\n- two')
    expect(applied('number', 'one\n\ntwo', 0, 8).after).toBe('1. one\n\n2. two')
  })
})

describe('code blocks', () => {
  it('give the fence its own line', () => {
    expect(applied('fence', 'run this', 8, 8)).toEqual({
      after: 'run this\n```\ncode\n```',
      selected: 'code',
    })
  })

  it('own their line at both ends in the middle of a line', () => {
    expect(applied('fence', 'before code after', 7, 11)).toEqual({
      after: 'before \n```\ncode\n```\n after',
      selected: 'code',
    })
  })

  it('add no trailing blank line at the end of the document', () => {
    expect(applied('fence', 'before code', 7, 11).after).toBe('before \n```\ncode\n```')
  })

  it.each([
    ['run this\nthen that', 0, 9, '```\nrun this\n```\nthen that'],
    ['before\nrun this', 6, 15, 'before\n```\nrun this\n```'],
    ['  indented\nnext', 0, 11, '```\n  indented\n```\nnext'],
  ])('leave out the newline the selection of %j picked up', (doc, from, to, expected) => {
    expect(applied('fence', doc, from, to).after).toBe(expected)
  })

  it('add no blank line at the start of a line', () => {
    expect(applied('fence', '', 0, 0).after).toBe('```\ncode\n```')
  })
})

describe('markableLines', () => {
  it('excludes fences, rules and table rows', () => {
    expect(markableLines('a\n```\nx\n```\n---\n| a |\n|---|\n| 1 |\nb')).toEqual([
      true,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      true,
    ])
  })
})
