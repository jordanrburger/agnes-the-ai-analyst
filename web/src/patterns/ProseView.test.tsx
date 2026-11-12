import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/errors'
import type { QueryLike } from './IndexPage'
import { DetailPage } from './DetailPage'
import { ProseBlock, ProseView, type ProseDocBlock, type ProseNav } from './ProseView'

interface Doc {
  title: string
  markdown: string
}

function view(
  markdown: string,
  extra: Omit<Partial<React.ComponentProps<typeof ProseView<Doc>>>, 'html' | 'blocks'> = {},
  query?: QueryLike<Doc>,
) {
  return render(
    <ProseView<Doc>
      query={query ?? { data: { title: 'Guide', markdown }, isPending: false, isError: false }}
      header={(doc) => ({ title: doc.title, eyebrow: 'Help' })}
      source={(doc) => doc.markdown}
      loading={<p>Loading guide…</p>}
      failed={<p>Failed to load</p>}
      notFound={<p>Guide not found</p>}
      {...extra}
    />,
  )
}

describe('ProseView — states', () => {
  it('renders only the loading node while pending', () => {
    view('# x', {}, { isPending: true, isError: false })
    expect(screen.getByText('Loading guide…')).toBeInTheDocument()
  })

  it('renders notFound on a 404 and failed on any other error', () => {
    view('x', {}, { isPending: false, isError: true, error: new ApiError('nope', 404) })
    expect(screen.getByText('Guide not found')).toBeInTheDocument()
    expect(screen.queryByText('Failed to load')).not.toBeInTheDocument()
  })

  it('renders failed for a server error', () => {
    view('x', {}, { isPending: false, isError: true, error: new ApiError('boom', 500) })
    expect(screen.getByText('Failed to load')).toBeInTheDocument()
  })

  it('keeps the page title as the h1 above the not-found and failed states when given one', () => {
    const { unmount } = view(
      'x',
      { title: 'News' },
      { isPending: false, isError: true, error: new ApiError('nope', 404) },
    )
    expect(screen.getByRole('heading', { level: 1, name: 'News' })).toBeInTheDocument()
    expect(screen.getByText('Guide not found')).toBeInTheDocument()
    unmount()
    view(
      'x',
      { title: 'News' },
      { isPending: false, isError: true, error: new ApiError('boom', 500) },
    )
    expect(screen.getByRole('heading', { level: 1, name: 'News' })).toBeInTheDocument()
    expect(screen.getByText('Failed to load')).toBeInTheDocument()
  })

  it('renders nothing for a failure with no failed node', () => {
    const { container } = view(
      'x',
      { failed: undefined },
      { isPending: false, isError: true, error: new ApiError('boom', 500) },
    )
    expect(container).toBeEmptyDOMElement()
  })
})

describe('ProseView — document', () => {
  it('puts the page title in the only h1 and demotes a Markdown h1', () => {
    view('# Inside\n\nbody')
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
    expect(screen.getByRole('heading', { level: 2, name: 'Inside' })).toBeInTheDocument()
  })

  it('gives every heading a stable id and a permalink to it', () => {
    view(
      '## Set up\n\n### Install\n\n## Set up\n\n## [Docs](/docs)\n\n## {table_id}\n\n## ![Chart](/images/chart.png)\n',
    )
    const first = screen.getAllByRole('heading', { level: 2, name: 'Set up' })
    expect(first.map((h) => h.id)).toEqual(['set-up', 'set-up-1'])
    expect(within(first[0]!).getByRole('link', { name: 'Link to Set up' })).toHaveAttribute(
      'href',
      '#set-up',
    )
    expect(screen.getByRole('heading', { level: 3, name: 'Install' }).id).toBe('install')
    const linked = screen.getByRole('heading', { level: 2, name: 'Docs' })
    expect(within(linked).getByRole('link', { name: 'Docs' })).toHaveAttribute('href', '/docs')
    expect(within(linked).getByRole('link', { name: 'Link to Docs' })).toHaveAttribute(
      'href',
      '#docs',
    )
    expect(linked.querySelector('a a')).toBeNull()
    expect(screen.getByRole('heading', { level: 2, name: '{table_id}' }).id).toBe('table-id')
    expect(screen.getByRole('link', { name: 'Link to Chart' })).toHaveAttribute('href', '#chart')
  })

  it('does not make a heading out of a # line inside a code fence', () => {
    view('## Real\n\n```bash\n# comment\nagnes pull\n```\n')
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(1)
  })

  it('scrolls to the heading the URL hash names once the document is on screen', () => {
    const scrolled: string[] = []
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = function () {
      scrolled.push(this.id)
    }
    window.location.hash = '#install'
    try {
      view('## Intro\n\n## Install\n')
      expect(scrolled).toEqual(['install'])
    } finally {
      Element.prototype.scrollIntoView = original
      window.location.hash = ''
    }
  })

  it('does not throw on a malformed percent escape in the URL hash', () => {
    const scrolled: string[] = []
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = function () {
      scrolled.push(this.id)
    }
    window.location.hash = '#chapter%'
    try {
      expect(() => view('## Chapter\n')).not.toThrow()
      expect(screen.getByRole('heading', { level: 2, name: 'Chapter' })).toBeInTheDocument()
      expect(scrolled).toEqual([])
    } finally {
      Element.prototype.scrollIntoView = original
      window.location.hash = ''
    }
  })

  it('gives every heading a unique id when a heading spells a generated suffix', () => {
    view('## Setup\n\n## Setup-1\n\n## Setup\n')
    const ids = screen.getAllByRole('heading', { level: 2 }).map((h) => h.id)
    expect(ids).toEqual(['setup', 'setup-1', 'setup-2'])
  })

  it('keeps the outline and the rendered headings in step around an empty heading and a ```js line', () => {
    view('## One\n\n##\n\n```\n```js\n## inside code\n```\n\n## Two\n', { toc: true })
    const toc = screen.getByRole('navigation', { name: 'On this page' })
    const targets = within(toc)
      .getAllByRole('link')
      .map((a) => a.getAttribute('href')?.slice(1))
    expect(targets).toEqual(['one', 'two'])
    for (const id of targets) expect(document.getElementById(id ?? '')).not.toBeNull()
  })

  it('renders a table of contents of the h2 and h3 headings when asked', () => {
    view('## One\n\n### One A\n\n#### Deep\n\n## Two\n', { toc: true })
    const toc = screen.getByRole('navigation', { name: 'On this page' })
    expect(
      within(toc)
        .getAllByRole('link')
        .map((a) => a.textContent),
    ).toEqual(['One', 'One A', 'Two'])
    expect(within(toc).getByRole('link', { name: 'One A' })).toHaveAttribute('href', '#one-a')
  })

  it('leaves the table of contents out by default and for a one-heading document', () => {
    view('## One\n\n## Two\n')
    expect(screen.queryByRole('navigation', { name: 'On this page' })).not.toBeInTheDocument()
    view('## Only\n', { toc: true })
    expect(screen.queryByRole('navigation', { name: 'On this page' })).not.toBeInTheDocument()
  })

  it('turns a [!WARNING] blockquote into a warn note and a plain one into a neutral note', () => {
    const { container } = view('> [!WARNING]\n> Do not do this\n\n> Just so you know\n')
    const warn = container.querySelector('.note--warn')
    expect(warn).toHaveTextContent('Do not do this')
    expect(warn).not.toHaveTextContent('[!WARNING]')
    expect(container.querySelector('.note--neutral')).toHaveTextContent('Just so you know')
  })

  it('renders an ordered list as numbered steps, honouring its start', () => {
    const { container } = view('1. First\n2. Second\n\ntext\n\n3. Third\n')
    const lists = container.querySelectorAll('ol.prose-view__steps')
    expect(lists).toHaveLength(2)
    expect((lists[1] as HTMLElement).style.counterReset).toContain('prose-step 2')
  })

  it('gives a fenced code block a copy button', () => {
    view('```bash\nagnes pull\n```\n')
    expect(screen.getByText('agnes pull')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /copy/i })).toBeInTheDocument()
  })

  it('renders tables through the design system', () => {
    view('| a | b |\n|---|---|\n| 1 | 2 |\n')
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'a' })).toBeInTheDocument()
  })

  it('renders the sibling nav with the current page marked, and the footer', () => {
    const nav: ProseNav = {
      label: 'Documentation pages',
      groups: [
        {
          heading: 'Getting started',
          items: [
            { href: '/documentation/a', label: 'A', current: true },
            { href: '/documentation/b', label: 'B' },
          ],
        },
      ],
    }
    view('body', { nav: () => nav, footer: () => <span>Ask in chat</span> })
    const sibling = screen.getByRole('navigation', { name: 'Documentation pages' })
    expect(within(sibling).getByRole('link', { name: 'A' })).toHaveAttribute('aria-current', 'page')
    expect(within(sibling).getByRole('link', { name: 'B' })).not.toHaveAttribute('aria-current')
    expect(screen.getByText('Ask in chat')).toBeInTheDocument()
  })

  it('opens an absolute link in a new tab without an opener', () => {
    view('[docs](https://example.com/x)')
    const link = screen.getByRole('link', { name: 'docs' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })
})

function block(markdown: string) {
  return render(<ProseBlock source={markdown} />)
}

describe.each([
  ['ProseView', view],
  ['ProseBlock', block],
])('%s — untrusted Markdown', (_name, renderMarkdown) => {
  const ATTACK = [
    'before',
    '<script>window.__pwned = 1</script>',
    '<img src="x" onerror="window.__pwned = 2">',
    '<iframe src="https://example.com"></iframe>',
    '<div onclick="window.__pwned = 3">click</div>',
    '<a href="javascript:window.__pwned = 4">raw html link</a>',
    '[markdown link](javascript:window.__pwned=5)',
    '[data link](data:text/html;base64,PHNjcmlwdD4=)',
    '[mixed case](JaVaScRiPt:window.__pwned=6)',
    '![image](javascript:window.__pwned=7)',
    '[entity](&#106;avascript:window.__pwned=8)',
    '[angle](<javascript:window.__pwned=9>)',
    '[vbscript](vbscript:msgbox)',
    'after',
  ].join('\n\n')

  it('renders no script, frame, handler or image element from raw HTML or an unsafe image source', () => {
    const { container } = renderMarkdown(ATTACK)
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('iframe')).toBeNull()
    expect(container.querySelector('img[src]')).toBeNull()
    expect(container.querySelector('[onerror]')).toBeNull()
    expect(container.querySelector('[onclick]')).toBeNull()
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined()
  })

  it('never emits a link or source whose scheme is javascript or data', () => {
    const { container } = renderMarkdown(ATTACK)
    const targets = [...container.querySelectorAll('[href], [src]')].map(
      (el) => el.getAttribute('href') ?? el.getAttribute('src') ?? '',
    )
    for (const target of targets) {
      expect(target.trim().toLowerCase()).not.toMatch(/^(javascript|data|vbscript):/)
    }
  })

  it('still renders the safe text around the attack', () => {
    renderMarkdown(ATTACK)
    expect(screen.getByText('before')).toBeInTheDocument()
    expect(screen.getByText('after')).toBeInTheDocument()
  })
})

describe('ProseView — cards layout', () => {
  const GUIDE =
    'Intro text.\n\n## Install\n\nRun:\n\n```\nagnes pull\n```\n\n### Detail\n\nMore.\n\n## Use\n\nDone.'

  it('keeps the article layout by default, with plain code blocks', () => {
    const { container } = view(GUIDE)
    expect(container.querySelector('.prose-view__section')).toBeNull()
    expect(container.querySelector('pre')).not.toBeNull()
  })

  it('puts the intro and each h2 section, with its sub-headings, in its own card', () => {
    const { container } = view(GUIDE, { layout: 'cards' })
    const cards = [...container.querySelectorAll('.prose-view__section')]
    expect(cards).toHaveLength(3)
    expect(cards[0]).toHaveTextContent('Intro text.')
    expect(
      within(cards[1] as HTMLElement).getByRole('heading', { name: 'Install' }),
    ).toBeInTheDocument()
    expect(
      within(cards[1] as HTMLElement).getByRole('heading', { name: 'Detail' }),
    ).toBeInTheDocument()
    expect(
      within(cards[2] as HTMLElement).getByRole('heading', { name: 'Use' }),
    ).toBeInTheDocument()
  })

  it('renders a code block as a copy field holding the code', () => {
    const { container } = view(GUIDE, { layout: 'cards' })
    expect(container.querySelector('pre')).toBeNull()
    const copy = screen.getByRole('button', { name: /agnes pull/ })
    expect(copy).toHaveTextContent(/^agnes pull$/)
  })

  it('keeps the heading anchors the table of contents links to', () => {
    const { container } = view(GUIDE, { layout: 'cards', toc: true })
    expect(container.querySelector('#install')).not.toBeNull()
    expect(container.querySelector('#detail')).not.toBeNull()
  })
})

describe('ProseBlock', () => {
  it('renders a Markdown block with the same headings, callouts and steps as ProseView', () => {
    block('## Install\n\n> [!WARNING]\n> Needs admin.\n\n1. Sign in\n2. Pull\n')
    expect(screen.getByRole('heading', { level: 2, name: 'Install' }).id).toBe('install')
    expect(screen.getByText('Needs admin.').closest('.note--warn')).not.toBeNull()
    expect(screen.getByRole('list')).toHaveClass('prose-view__steps')
  })

  it('renders no page chrome of its own', () => {
    const { container } = block('Just text.')
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    expect(container.querySelector('.prose-view, article, nav')).toBeNull()
    expect(screen.getByText('Just text.')).toBeInTheDocument()
  })

  it('renders a Markdown section body on a DetailPage', () => {
    render(
      <DetailPage<{ name: string; readme: string }>
        query={{
          data: { name: 'Plugin', readme: '## Usage\n\nRun `agnes pull`.' },
          isPending: false,
          isError: false,
        }}
        header={(item) => ({ eyebrow: 'Plugin', title: item.name })}
        sections={(item) => [
          { id: 'readme', title: 'README', body: <ProseBlock source={item.readme} /> },
        ]}
        loading={<p>Loading</p>}
        notFound={<p>Missing</p>}
      />,
    )
    const section = document.getElementById('readme')!
    expect(within(section).getByRole('heading', { name: 'Usage' })).toHaveAttribute('id', 'usage')
    expect(within(section).getByText('agnes pull')).toBeInTheDocument()
  })
})

describe('ProseView — typed blocks', () => {
  const blocks = (): ProseDocBlock[] => [
    { kind: 'prose', id: 'overview', source: '## What it does\n\nText.' },
    {
      kind: 'capabilities',
      title: 'Capabilities',
      id: 'caps',
      items: [
        {
          title: 'Query',
          text: 'Ask questions.',
          requires: 'Requires a data source',
          status: { label: 'Available', tone: 'ready' },
        },
      ],
    },
    { kind: 'divider', label: 'Below: for builders' },
    { kind: 'screenshot', src: '/shot.png', alt: 'Shot', width: 800, height: 400, caption: 'Cap' },
    { kind: 'prose', source: '## Overview\n\nMore.' },
  ]

  function blocksView() {
    return render(
      <ProseView<Doc>
        query={{ data: { title: 'Features', markdown: '' }, isPending: false, isError: false }}
        header={(doc) => ({ title: doc.title })}
        blocks={blocks}
        toc
        loading={<p>Loading</p>}
        notFound={<p>Missing</p>}
      />,
    )
  }

  it('uses caller-given section ids for headings and the table of contents', () => {
    blocksView()
    expect(screen.getByRole('heading', { name: 'What it does' })).toHaveAttribute('id', 'overview')
    expect(screen.getByRole('heading', { name: 'Capabilities' })).toHaveAttribute('id', 'caps')
    const toc = screen.getByRole('navigation', { name: 'On this page' })
    expect(within(toc).getByRole('link', { name: 'What it does' })).toHaveAttribute(
      'href',
      '#overview',
    )
    expect(within(toc).getByRole('link', { name: 'Capabilities' })).toHaveAttribute('href', '#caps')
  })

  it('keeps an auto id from colliding with a later explicit one', () => {
    blocksView()
    expect(screen.getByRole('heading', { name: 'Overview' })).toHaveAttribute('id', 'overview-1')
  })

  it('links every same-named heading across blocks to its own heading', () => {
    render(
      <ProseView<Doc>
        query={{ data: { title: 'Features', markdown: '' }, isPending: false, isError: false }}
        header={(doc) => ({ title: doc.title })}
        blocks={() => [
          { kind: 'prose', source: 'Intro\r\n---\r\n\r\nText.' },
          { kind: 'prose', source: '> Intro\n> ---\n\nQuoted.' },
          { kind: 'prose', source: '## Intro\n\nMore.' },
          { kind: 'prose', source: 'Plain\n- item\n---\n\nAfter.' },
        ]}
        toc
        loading={<p>Loading</p>}
        notFound={<p>Missing</p>}
      />,
    )
    const toc = screen.getByRole('navigation', { name: 'On this page' })
    const links = within(toc).getAllByRole('link', { name: 'Intro' })
    expect(links).toHaveLength(3)
    const targets = links.map((link) =>
      document.getElementById(link.getAttribute('href')!.slice(1)),
    )
    expect(new Set(targets).size).toBe(3)
    targets.forEach((target) => expect(target).toHaveTextContent('Intro'))
    expect(screen.queryByRole('heading', { name: /Plain/ })).toBeNull()
    expect(within(toc).queryByRole('link', { name: /Plain/ })).toBeNull()
  })

  it('renders capability cards, the divider band and a lazy framed screenshot', () => {
    blocksView()
    expect(screen.getByText('Requires a data source')).toBeInTheDocument()
    expect(screen.getByText('Available')).toBeInTheDocument()
    expect(screen.getByRole('separator', { name: 'Below: for builders' })).toBeInTheDocument()
    const image = screen.getByAltText('Shot')
    expect(image).toHaveAttribute('loading', 'lazy')
    expect(image).toHaveAttribute('width', '800')
    expect(screen.getByText('Cap')).toBeInTheDocument()
  })
})

describe('ProseBlock images', () => {
  it('shows an off-host image in a heading as text inside the heading anchor', () => {
    const { container } = render(
      <ProseBlock source={'## ![Chart](https://images.example.com/c.png)\n\ntext'} />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelectorAll('a a')).toHaveLength(0)
    expect(screen.getByRole('heading', { name: 'Chart' })).toBeInTheDocument()
  })
})
