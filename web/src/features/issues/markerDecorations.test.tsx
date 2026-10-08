import { EditorSelection, EditorState } from '@codemirror/state'
import { render } from '@testing-library/react'
import { TooltipProvider } from '@keboola/design'
import { describe, expect, it } from 'vitest'
import { IssueMarkdown } from './IssueMarkdown'
import { buildMarkerDecorations, issueMarkdown } from './markerDecorations'

function previewText(doc: string, caret = doc.length) {
  const state = EditorState.create({
    doc,
    selection: EditorSelection.cursor(caret),
    extensions: [issueMarkdown()],
  })
  const hidden = new Array<boolean>(doc.length).fill(false)
  const opens = new Map<number, number>()
  const closes = new Map<number, number>()
  buildMarkerDecorations(state).between(0, doc.length, (from, to, value) => {
    if (value.point) {
      for (let i = from; i < to; i++) hidden[i] = true
    } else {
      opens.set(from, (opens.get(from) ?? 0) + 1)
      closes.set(to, (closes.get(to) ?? 0) + 1)
    }
  })
  let out = ''
  for (let i = 0; i <= doc.length; i++) {
    out += '»'.repeat(closes.get(i) ?? 0) + '«'.repeat(opens.get(i) ?? 0)
    if (i < doc.length && !hidden[i]) out += doc.charAt(i)
  }
  return out
}

function rendersAsLink(source: string) {
  const { container } = render(
    <TooltipProvider>
      <IssueMarkdown>{source}</IssueMarkdown>
    </TooltipProvider>,
  )
  const anchors = container.querySelectorAll('a')
  const anchor = anchors[0]
  return anchors.length === 1 && !!anchor?.getAttribute('href') && !!anchor.textContent?.trim()
}

describe('the live preview', () => {
  it('hides inline marks away from the caret and shows them under it', () => {
    expect(previewText('**bold** text\nnext')).toBe('bold text\nnext')
    expect(previewText('**bold** text\nnext', 3)).toBe('**bold** text\nnext')
  })

  it('hides heading and quote marks on other lines', () => {
    expect(previewText('# Title\n\n> quoted\n\nend')).toBe(' Title\n\n quoted\n\nend')
  })

  it('hides a fence with its lines when the caret is outside', () => {
    expect(previewText('text\n```\ncode\n```\nafter')).toBe('text\ncode\nafter')
  })

  it.each([8, 14, 6])('shows a fence as typed with the caret at %i', (caret) => {
    const doc = 'text\n```\ncode\n```\nafter'
    expect(previewText(doc, caret)).toBe(doc)
  })

  it.each([
    ['```js\nx\n```\nz', 'x\nz'],
    ['~~~\nx\n~~~\nz', 'x\nz'],
    ['````\n```\n````\nz', '```\nz'],
    ['```\n```\nz', '\nz'],
  ])('hides the fence spelling %j as the parser reads it', (doc, expected) => {
    expect(previewText(doc)).toBe(expected)
  })

  it('hides an unterminated fence that runs to the end of the document', () => {
    expect(previewText('a\n```\nnever closed', 0)).toBe('a\nnever closed')
  })

  it('hides only the fence of a fence that shares its line', () => {
    expect(previewText('- ```\n  y\n  ```\n\nz')).toBe('- \n  y\n\nz')
    const quoted = previewText('> ```\n> code\n> ```\n\nz')
    expect(quoted).not.toContain('`')
    expect(quoted).toContain('code')
  })

  it.each(['see https://example.com now', 'see www.example.com now'])(
    'leaves the bare address in %j as typed',
    (doc) => {
      expect(previewText(doc)).toBe(doc)
    },
  )

  it.each([
    ['[t](http://u) x\n\nnext', '«t» x\n\nnext'],
    ['[t](http://u "title") x\n\nnext', '«t» x\n\nnext'],
    ['[a]( http://u ) x\n\nnext', '«a» x\n\nnext'],
    ['[**b**](/p) x\n\nnext', '«b» x\n\nnext'],
    ['[e](//evil.example/x) x\n\nnext', '«e» x\n\nnext'],
    ['[s](<u v>) x\n\nnext', '«s» x\n\nnext'],
  ])('shows the link %j as its text only', (doc, expected) => {
    expect(previewText(doc)).toBe(expected)
  })

  it('shows the link source with the caret inside it', () => {
    expect(previewText('[t](http://u) x', 2)).toBe('[«t»](http://u) x')
  })

  it.each([
    '[x]() x',
    '[x](javascript:alert(1)) x',
    '[x](ftp://u) x',
    '[](http://u) x',
    '[WIP] fix',
    '[t][ref] x',
    '[link](u',
    '![alt](http://u) x',
    '<https://x.com> x',
    '[ref]: https://x.com',
  ])('promises nothing for %j the thread does not render as a link', (doc) => {
    expect(previewText(doc, 0)).not.toContain('«')
    expect(previewText(doc)).toBe(doc)
  })

  it.each(['Title\n=====', '    indented code'])('does not parse %j', (doc) => {
    expect(previewText(doc, 0)).toBe(doc)
  })
})

describe('the link verdict', () => {
  it.each([
    '[t](http://u)',
    '[t](HTTPS://X)',
    '[t](mailto:a@b.c)',
    '[t](//evil.example/x)',
    '[t](<u v>)',
    '[t](#frag)',
    '[t](?q=1)',
    '[t](rel/path)',
    '[t](a/b:c)',
    '[t](http://u "title")',
    '[**b**](/p)',
    '[x]()',
    '[x](javascript:alert(1))',
    '[x](JavaScript:x)',
    '[x](ftp://u)',
    '[x](data:text/html,x)',
    '[x](vbscript:x)',
    '[](http://u)',
    '[WIP] fix',
    '[t][ref]',
    '[link](u',
  ])('of %j matches what the thread renders', (source) => {
    const promised = previewText(`${source} x`).includes('«')
    expect(promised).toBe(rendersAsLink(`${source} x`))
  })
})
