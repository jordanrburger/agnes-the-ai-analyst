import { TooltipProvider } from '@keboola/design'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { SidePanel } from '../../patterns/SidePanel'
import { pasteInto, placeCaretAtEnd, selectAllText, typeComment } from './commentEditorTesting'
import { IssueCommentEditor } from './IssueCommentEditor'
import { IssueMarkdown } from './IssueMarkdown'

function Harness({
  initial = '',
  max = 20,
  spy,
  onSubmit = () => {},
}: {
  initial?: string
  max?: number
  spy?: (v: string) => void
  onSubmit?: () => void
}) {
  const [value, setValue] = useState(initial)
  return (
    <TooltipProvider>
      <IssueCommentEditor
        id="draft"
        label="Reply"
        value={value}
        onChange={(next) => {
          spy?.(next)
          setValue(next)
        }}
        onSubmit={onSubmit}
        placeholder="Write…"
        maxLength={max}
      />
      <button type="button" onClick={() => setValue('')}>
        reset
      </button>
    </TooltipProvider>
  )
}

async function mountEditor() {
  const spy = vi.fn()
  const panelChange = vi.fn()
  const view = render(
    <SidePanel open onOpenChange={panelChange} title="Report">
      <Harness spy={spy} max={8000} />
    </SidePanel>,
  )
  const box = await screen.findByLabelText('Reply')
  return {
    ...view,
    box,
    panelChange,
    toolbar: () =>
      within(screen.getByRole('dialog', { name: 'Report' })).getByRole('toolbar', {
        name: 'Formatting options',
      }),
    exported: () => spy.mock.lastCall?.[0] as string | undefined,
  }
}

function thread(markdown: string): HTMLElement {
  return render(
    <TooltipProvider>
      <IssueMarkdown>{markdown}</IssueMarkdown>
    </TooltipProvider>,
  ).container
}

function linkTargets(html: HTMLElement): string[] {
  return within(html)
    .getAllByRole('link')
    .map((a) => decodeURI(a.getAttribute('href') ?? ''))
}

const texts = (nodes: HTMLElement[]) => nodes.map((node) => node.textContent)

type User = ReturnType<typeof userEvent.setup>

const click = (name: string) => (toolbar: HTMLElement, user: User) =>
  user.click(within(toolbar).getByRole('button', { name }))

const linkPanel = () => screen.findByRole('dialog', { name: 'Insert Link' })

const TOOLBAR_ACTIONS: [string, (toolbar: HTMLElement, user: User) => Promise<void>, string][] = [
  ['bold', click('Bold'), '**word**'],
  ['italic', click('Italic'), '*word*'],
  ['strikethrough', click('Strikethrough'), '~~word~~'],
  ['inline code', click('Inline Code'), '`word`'],
  ['bullet list', click('Bullet List'), '- word'],
  ['numbered list', click('Numbered List'), '1. word'],
  ['quote', click('Quote'), '> word'],
  ['code block', click('Code Block'), '```\nword\n```'],
  [
    'heading',
    async (toolbar, user) => {
      await user.click(within(toolbar).getByRole('button', { name: /Normal/ }))
      await user.click(await screen.findByRole('menuitem', { name: 'Heading 2' }))
    },
    '## word',
  ],
  [
    'link',
    async (toolbar, user) => {
      await click('Insert Link')(toolbar, user)
      await user.click(within(await linkPanel()).getByLabelText('URL'))
      await user.keyboard('https://example.com/a_b{Enter}')
    },
    '[word](https://example.com/a_b)',
  ],
]

const URL_WITH_MARKS = 'https://example.com/a_b/~c?q=*x*&r=`y`'

const PASTES: [string, string, string, (html: HTMLElement, box: HTMLElement) => void][] = [
  [
    'a fence',
    '```\nSELECT * FROM t_x\n```',
    '```\nSELECT * FROM t_x\n```',
    (html) => expect(within(html).getByRole('code').textContent).toBe('SELECT * FROM t_x\n'),
  ],
  [
    'a list',
    '- one\n- two',
    '- one\n- two',
    (html) => {
      expect(within(html).getAllByRole('list')).toHaveLength(1)
      expect(texts(within(html).getAllByRole('listitem'))).toEqual(['one', 'two'])
    },
  ],
  [
    'a nested list',
    '- a\n    - b\n- c',
    '- a\n    - b\n- c',
    (html) => {
      const [outer, inner] = within(html).getAllByRole('list')
      expect(outer?.contains(inner ?? null)).toBe(true)
      expect(texts(within(inner as HTMLElement).getAllByRole('listitem'))).toEqual(['b'])
    },
  ],
  [
    'a table',
    '| a | b |\n| --- | --- |\n| 1 | 2 |',
    '| a | b |\n| --- | --- |\n| 1 | 2 |',
    (html) => {
      const table = within(html).getByRole('table')
      expect(texts(within(table).getAllByRole('columnheader'))).toEqual(['a', 'b'])
      expect(texts(within(table).getAllByRole('cell'))).toEqual(['1', '2'])
    },
  ],
  [
    'a stack trace with an indented line',
    'Traceback (most recent call last):\n  File "app.py", line 3, in <module>\n    raise ValueError("bad_id")\nValueError: bad_id',
    'Traceback (most recent call last):\n  File "app.py", line 3, in <module>\n    raise ValueError("bad\\_id")\nValueError: bad\\_id',
    (html) => {
      expect(within(html).queryByRole('code')).toBeNull()
      expect(within(html).getAllByRole('paragraph')).toHaveLength(1)
      expect(html.textContent).toContain('raise ValueError("bad_id")')
    },
  ],
  [
    'bold',
    '**bold** words',
    '**bold** words',
    (html) => expect(within(html).getByRole('strong').textContent).toBe('bold'),
  ],
  [
    'a bare URL',
    `see ${URL_WITH_MARKS} ok`,
    `see ${URL_WITH_MARKS} ok`,
    (html, box) => {
      expect(linkTargets(html)).toEqual([URL_WITH_MARKS])
      expect(within(box).getByRole('link').textContent).toBe(URL_WITH_MARKS)
    },
  ],
]

describe('IssueCommentEditor', () => {
  it('labels the editable box and links it to the counter', async () => {
    render(<Harness />)
    const box = await screen.findByLabelText('Reply')
    expect(box.getAttribute('contenteditable')).toBe('true')
    expect(box.id).toBe('draft')
    expect(box.getAttribute('aria-describedby')).toBe('draft-count')
    expect(screen.getByText('0 / 20')).toBeTruthy()
  })

  it('reports typed text as Markdown and counts it', async () => {
    const spy = vi.fn()
    render(<Harness spy={spy} />)
    const box = await screen.findByLabelText('Reply')
    typeComment(box, 'hello')
    await waitFor(() => expect(spy).toHaveBeenLastCalledWith('hello'))
    expect(screen.getByText('5 / 20')).toBeTruthy()
  })

  it('marks the box invalid and announces it when the draft is over the limit', async () => {
    render(<Harness initial={'x'.repeat(25)} max={20} />)
    const box = await screen.findByLabelText('Reply')
    await waitFor(() => expect(box.getAttribute('aria-invalid')).toBe('true'))
    expect(screen.getByText('25 / 20').className).toContain('tw:text-destructive')
    expect(screen.getByRole('status').textContent).toBe('Comment is over the 20 character limit.')
  })

  it('submits on Cmd/Ctrl+Enter', async () => {
    const onSubmit = vi.fn()
    render(<Harness initial="ready" onSubmit={onSubmit} />)
    const box = await screen.findByLabelText('Reply')
    act(() => box.focus())
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true })
    expect(onSubmit).toHaveBeenCalledTimes(1)
  })

  it('clears the box when the value is reset from outside', async () => {
    render(<Harness initial="draft text" />)
    const box = await screen.findByLabelText('Reply')
    await waitFor(() => expect(box.textContent).toBe('draft text'))
    fireEvent.click(screen.getByRole('button', { name: 'reset' }))
    await waitFor(() => expect(box.textContent).toBe(''))
    expect(screen.getByText('0 / 20')).toBeTruthy()
  })

  it('focuses the box when the label is clicked', async () => {
    render(<Harness />)
    const box = await screen.findByLabelText('Reply')
    fireEvent.click(screen.getByText('Reply'))
    expect(document.activeElement).toBe(box)
  })

  it('applies each toolbar action to the selection inside the panel', async () => {
    for (const [name, apply, expected] of TOOLBAR_ACTIONS) {
      const user = userEvent.setup({ delay: null })
      const { box, toolbar, exported, unmount } = await mountEditor()
      typeComment(box, 'word')
      selectAllText(box)
      await apply(toolbar(), user)
      await waitFor(() => expect(exported(), name).toBe(expected))
      unmount()
    }
  })

  it('exports a bare URL as written, so the thread links the same address', async () => {
    const { box, exported } = await mountEditor()
    typeComment(box, `see ${URL_WITH_MARKS} ok`)
    await waitFor(() => expect(exported()).toBe(`see ${URL_WITH_MARKS} ok`))
    expect(linkTargets(thread(exported() ?? ''))).toEqual([URL_WITH_MARKS])
  })

  it('reads a plain-text paste as markdown, so the thread shows what was pasted', async () => {
    for (const [name, pasted, expected, check] of PASTES) {
      const { box, exported, unmount } = await mountEditor()
      placeCaretAtEnd(box)
      expect(pasteInto(box, { text: pasted }), name).toBe(true)
      await waitFor(() => expect(exported(), name).toBe(expected))
      const html = thread(expected)
      if (expected !== pasted) expect(html.textContent, name).toBe(thread(pasted).textContent)
      check(html, box)
      unmount()
    }
  })

  it('closes only the link panel on Escape, leaving the issue panel open', async () => {
    const user = userEvent.setup({ delay: null })
    const { toolbar, panelChange } = await mountEditor()
    await click('Insert Link')(toolbar(), user)
    await linkPanel()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Insert Link' })).toBeNull())
    expect(panelChange).not.toHaveBeenCalled()
    await user.keyboard('{Escape}')
    expect(panelChange).toHaveBeenCalledWith(false)
  })

  it('keeps an HTML paste on the HTML import', async () => {
    const { box, exported } = await mountEditor()
    placeCaretAtEnd(box)
    pasteInto(box, { html: '<p>one <b>two</b></p><p>three</p>', text: '- one\n- two\n- three' })
    await waitFor(() => expect(exported()).toBe('one **two**\n\nthree'))
  })
})

describe('IssueCommentEditor images', () => {
  it('shows an image on another host as a link instead of loading it', async () => {
    render(
      <Harness
        initial={'![p](https://evil.example.com/px.png) ![own](/api/issues/i1/attachments/a1)'}
        max={8000}
      />,
    )
    const box = await screen.findByLabelText('Reply')
    await waitFor(() => expect(within(box).getByRole('link', { name: 'p' })).toBeInTheDocument())
    expect(within(box).getByRole('link', { name: 'p' })).toHaveAttribute(
      'href',
      'https://evil.example.com/px.png',
    )
    expect([...box.querySelectorAll('img')].map((img) => img.getAttribute('src'))).toEqual([
      '/api/issues/i1/attachments/a1',
    ])
  })
})
