import type { ReactNode } from 'react'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Markdown, TooltipProvider, getChatInlineIconName } from '@keboola/design'
import { describe, expect, it } from 'vitest'
import { IssueMarkdown } from './IssueMarkdown'
import { useRemovedAttachmentComponents } from './removedAttachments'

function mount(ui: ReactNode) {
  return render(<TooltipProvider>{ui}</TooltipProvider>).container
}

function renderIssue(body: string) {
  return mount(<IssueMarkdown>{body}</IssueMarkdown>)
}

function renderDesign(body: string) {
  return mount(<Markdown>{body}</Markdown>)
}

function paragraphs(container: HTMLElement) {
  return [...container.querySelectorAll('p')].map((p) => p.innerHTML)
}

describe('IssueMarkdown line breaks', () => {
  it('turns a single newline into a line break inside one paragraph', () => {
    expect(paragraphs(renderIssue('line one\nline two'))).toEqual(['line one<br>\nline two'])
  })

  it('treats a carriage-return newline the same way', () => {
    const container = renderIssue('line one\r\nline two')
    expect(container.querySelectorAll('p')).toHaveLength(1)
    expect(container.querySelectorAll('br')).toHaveLength(1)
  })

  it('keeps a blank line as a paragraph boundary, with no break', () => {
    const container = renderIssue('first\n\nsecond')
    expect(paragraphs(container)).toEqual(['first', 'second'])
    expect(container.querySelector('br')).toBeNull()
  })

  it.each(['one  \ntwo', 'one\\\ntwo'])('does not double the CommonMark hard break %j', (body) => {
    expect(renderIssue(body).querySelectorAll('br')).toHaveLength(1)
  })

  it('breaks the lines of a quote and keeps the quote whole', () => {
    const container = renderIssue('> first\n> second')
    expect(container.querySelectorAll('blockquote')).toHaveLength(1)
    expect(container.querySelector('blockquote br')).not.toBeNull()
  })
})

describe('IssueMarkdown inline and block constructs', () => {
  it('renders bold, italic and strikethrough', () => {
    const p = renderIssue('**bold** *italic* _also_ ~~gone~~').querySelector('p')
    expect(p?.querySelector('strong')).toHaveTextContent('bold')
    expect([...(p?.querySelectorAll('em') ?? [])].map((em) => em.textContent)).toEqual([
      'italic',
      'also',
    ])
    expect(p?.querySelector('del')).toHaveTextContent('gone')
  })

  it('renders a heading at its own level', () => {
    const container = renderIssue('# Title\n\n###### Small')
    expect(container.querySelector('h1')).toHaveTextContent('Title')
    expect(container.querySelector('h6')).toHaveTextContent('Small')
  })

  it('renders a horizontal rule', () => {
    expect(renderIssue('above\n\n---\n\nbelow').querySelector('hr')).not.toBeNull()
  })

  it('renders a table with no break in its cells', () => {
    const container = renderIssue('| a | b |\n| --- | --- |\n| 1 | 2 |')
    expect([...container.querySelectorAll('th')].map((th) => th.textContent)).toEqual(['a', 'b'])
    expect([...container.querySelectorAll('td')].map((td) => td.textContent)).toEqual(['1', '2'])
    expect(container.querySelector('br')).toBeNull()
  })

  it('takes a lazy line into the quote, on its own line', () => {
    const container = renderIssue('> quote\nlazy line')
    expect(container.querySelectorAll('blockquote')).toHaveLength(1)
    expect(container.querySelector('blockquote')).toHaveTextContent('quote lazy line')
    expect(container.querySelector('blockquote br')).not.toBeNull()
  })

  it('shows raw HTML as its source text', () => {
    const container = renderIssue('<b>bold</b> and <script>x</script>')
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
  })
})

describe('IssueMarkdown lists', () => {
  it('keeps list items as items, with no break between them', () => {
    const container = renderIssue('- one\n- two\n- three')
    expect([...container.querySelectorAll('ul > li')].map((li) => li.textContent)).toEqual([
      'one',
      'two',
      'three',
    ])
    expect(container.querySelector('br')).toBeNull()
  })

  it('honours an ordered list start and nests an indented list', () => {
    const container = renderIssue('3. three\n4. four\n   - nested')
    expect(container.querySelector('ol')?.getAttribute('start')).toBe('3')
    expect(container.querySelector('ol li ul li')?.textContent).toBe('nested')
  })

  it('breaks a continuation line inside one item', () => {
    const container = renderIssue('- first line\n  second line')
    expect(container.querySelectorAll('li')).toHaveLength(1)
    expect(container.querySelector('li br')).not.toBeNull()
  })

  it('renders a task list item as a disabled checkbox', () => {
    const box = renderIssue('- [x] done').querySelector('li input[type="checkbox"]')
    expect(box).toBeChecked()
    expect(box).toBeDisabled()
  })
})

describe('IssueMarkdown code', () => {
  it('keeps a fenced block verbatim, newlines included, with no break element', () => {
    const container = renderIssue('```\nline one\nline two\n```')
    expect(container.querySelector('pre code')?.textContent).toBe('line one\nline two\n')
    expect(container.querySelector('br')).toBeNull()
  })

  it('keeps inline code as code', () => {
    expect(renderIssue('run `agnes pull` now').querySelector('p code')?.textContent).toBe(
      'agnes pull',
    )
  })

  it.each(['mermaid', 'flint', 'flint-chart'])('keeps a %s fence as code', (language) => {
    const body = '```' + language + '\ngraph TD\nA-->B\n```'
    const design = renderDesign(body)
    expect(design.querySelector('pre')).toBeNull()

    const issue = renderIssue(body)
    expect(issue.querySelector('pre code')?.textContent).toBe('graph TD\nA-->B\n')
  })

  it('keeps an icon token as inline code', () => {
    expect(getChatInlineIconName('icon:check')).toBeDefined()
    expect(renderDesign('`icon:check`').querySelector('code')).toBeNull()

    expect(renderIssue('`icon:check`').querySelector('code')?.textContent).toBe('icon:check')
  })
})

describe('IssueMarkdown links and images', () => {
  it('opens an absolute link in a new tab', () => {
    const link = renderIssue('[docs](https://example.com/x)').querySelector('a')
    expect(link?.getAttribute('href')).toBe('https://example.com/x')
    expect(link?.getAttribute('target')).toBe('_blank')
    expect(link?.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it.each([
    'javascript:alert(1)',
    'JaVaScRiPt:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'vbscript:msgbox(1)',
  ])('neutralises a %s destination', (destination) => {
    const links = renderIssue('[x](' + destination + ')').querySelectorAll('a')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveTextContent('x')
    expect(links[0]?.getAttribute('href')).toBe('')
  })

  it('links a protocol-relative destination like any other host', () => {
    const link = renderIssue('[x](//example.com/x)').querySelector('a')
    expect(link?.getAttribute('href')).toBe('//example.com/x')
    expect(link?.getAttribute('target')).toBeNull()
  })

  it.each([
    ['https://example.com/x', 'https://example.com/x'],
    ['www.example.com', 'http://www.example.com'],
  ])('autolinks a bare %s', (text, href) => {
    expect(
      renderIssue('see ' + text)
        .querySelector('a')
        ?.getAttribute('href'),
    ).toBe(href)
  })

  it('keeps an escaped image literal', () => {
    const container = renderIssue('!\\[x](https://example.com/x.png)')
    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toBe('![x](https://example.com/x.png)')
  })

  it('keeps escaped markers literal', () => {
    expect(renderIssue('\\*not emphasis\\*').querySelector('p')?.innerHTML).toBe('*not emphasis*')
  })

  it('draws a remote image', () => {
    expect(
      renderIssue('![x](https://example.com/x.png)').querySelector('img')?.getAttribute('src'),
    ).toBe('https://example.com/x.png')
  })

  it('draws a minted attachment image that opens at full size', async () => {
    const container = renderIssue('![shot.png](/api/issues/i1/attachments/a1 "Q3 numbers")')
    const img = container.querySelector('img')
    expect(img?.getAttribute('src')).toBe('/api/issues/i1/attachments/a1')
    expect(img?.getAttribute('alt')).toBe('shot.png')
    expect(img?.getAttribute('title')).toBe('Q3 numbers')
    await userEvent.click(within(container).getByRole('button', { name: /shot\.png/ }))
    expect(screen.getByRole('dialog', { name: 'shot.png' })).toBeInTheDocument()
  })

  it.each([
    '[![shot.png](/api/issues/i1/attachments/a1)](https://example.com)',
    '[**![shot.png](/api/issues/i1/attachments/a1)**](https://example.com)',
    '[![shot.png][img]](https://example.com)\n\n[img]: /api/issues/i1/attachments/a1',
  ])('leaves a linked image to its link: %j', (body) => {
    const container = renderIssue(body)
    const link = within(container).getByRole('link')
    expect(within(link).getByRole('img', { name: 'shot.png' })).toBeInTheDocument()
    expect(within(container).queryByRole('button')).toBeNull()
  })
})

function ThreadComment({ body }: { body: string }) {
  const components = useRemovedAttachmentComponents('i1', [{ id: 'gone', filename: 'old.png' }])
  return <IssueMarkdown components={components}>{body}</IssueMarkdown>
}

describe('IssueMarkdown with removed attachments', () => {
  it('keeps both the removed placeholder and the line break', () => {
    const container = mount(
      <ThreadComment
        body={
          'before\n![old.png](/api/issues/i1/attachments/gone)\n![new.png](/api/issues/i1/attachments/kept)\n```mermaid\ngraph TD\n```'
        }
      />,
    )
    expect(container.querySelector('.iss-file-removed-inline')?.textContent).toContain('old.png')
    expect(container.querySelector('img')?.getAttribute('src')).toBe(
      '/api/issues/i1/attachments/kept',
    )
    expect(within(container).getByRole('button', { name: /new\.png/ })).toBeInTheDocument()
    expect(container.querySelectorAll('br')).toHaveLength(2)
    expect(container.querySelector('pre code')?.textContent).toBe('graph TD\n')
  })
})
