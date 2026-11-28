import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApprovalDetail } from './ApprovalDecision'
import {
  actionLabel,
  approvalTitle,
  escapeHidden,
  hasHiddenChars,
  originPath,
} from './approvalModel'
import { APPROVAL } from './testing/fixtures'
import type { WorkflowApproval } from './types'

function show(input: Record<string, unknown>, extra: Partial<WorkflowApproval> = {}) {
  const approval = {
    ...APPROVAL,
    contract: 'artifact.update',
    content: {
      destination: { artifact: 'art-1' },
      payload: { contract: 'artifact.update', input },
      evidence: {},
    },
    ...extra,
  } as unknown as WorkflowApproval
  return render(<ApprovalDetail approval={approval} onDecide={vi.fn()} />)
}

function region(name: string): HTMLElement {
  return screen.getByRole('region', { name })
}

describe('action labels', () => {
  it('names known actions in plain words and falls back to the contract id', () => {
    expect(actionLabel('artifact.update')).toBe('Update an artifact')
    expect(actionLabel('slack.post_message')).toBe('Post to Slack')
    expect(actionLabel('email.send')).toBe('Send an email')
    expect(actionLabel('jira.create_issue')).toBe('Create a Jira issue')
    expect(actionLabel('linear.create_comment')).toBe('Comment in Linear')
    expect(actionLabel('phone.call')).toBe('Phone call')
    expect(actionLabel('agent.start')).toBe('Start an agent')
    expect(actionLabel('custom.thing')).toBe('custom.thing')
    expect(approvalTitle('update_report_alert', 'artifact.update')).toBe(
      'Update report alert · Update an artifact',
    )
  })

  it('leads with what happens and where, naming the artifact by its title', () => {
    show(
      { artifact: 'art-1', markdown: 'x', note: 'Staged by the brief' },
      { destination_titles: { artifact: 'Staged list prices' } },
    )
    expect(screen.getByText(/^Publishes a new version/).textContent).toBe(
      'Publishes a new version of the artifact Staged list prices, with the note “Staged by the brief”.',
    )
    expect(screen.getByText('Staged list prices', { selector: 'strong' })).toBeInTheDocument()
    expect(screen.getByTitle('art-1').textContent).toBe('Staged list prices')
    expect(screen.queryByText('art-1')).toBeNull()
    expect(screen.queryByText('artifact.update')).toBeNull()
    expect(screen.getByText(/^Asked/).textContent).toMatch(/· expires .+ · sent exactly as shown$/)
  })

  it('names a row only when it sends exactly the destination it names', () => {
    show(
      { artifact: 'art-2', markdown: 'x' },
      { destination_titles: { artifact: 'Staged list prices' } },
    )
    expect(screen.getByText('art-2')).toBeInTheDocument()
    expect(screen.queryByTitle('art-1')).toBeNull()
    const titles = screen.getAllByText('Staged list prices')
    expect(titles).toHaveLength(1)
    expect(screen.getByText(/^Publishes a new version/)).toContainElement(titles[0]!)
  })

  it('keeps the id on hover when the reader cannot open the artifact', () => {
    show({ markdown: 'x' })
    expect(screen.getByText(/^Publishes a new version/).textContent).toBe(
      'Publishes a new version of an artifact you can’t open.',
    )
    expect(screen.getByText('an artifact you can’t open')).toHaveAttribute('title', 'art-1')
  })
})

describe('exactly what is sent', () => {
  it('shows envelope input fields as rows and keeps the text exactly as stored', () => {
    const text = '  # Title\r\n\r\nline two 🚀  \n'
    show({ markdown: text, retries: 3 })
    expect(region('Markdown').textContent).toBe(text)
    expect(screen.getByText('3')).toBeInTheDocument()
  })

  it('keeps a long unbroken string whole and wrapped', () => {
    const text = 'a'.repeat(300)
    show({ markdown: text })
    const pre = region('Markdown')
    expect(pre.textContent).toBe(text)
    expect(pre.getAttribute('data-wrap')).toBe('true')
  })

  it('keeps arrays as arrays', () => {
    show({ to: ['a@example.com', 'b@example.com'] })
    expect(region('To').textContent).toBe(
      JSON.stringify(['a@example.com', 'b@example.com'], null, 2),
    )
  })

  it('falls back to the full JSON for an unknown shape', () => {
    show(
      {},
      {
        content: {
          destination: { channel: '#c' },
          payload: { text: 'odd shape' },
          evidence: {},
        },
      },
    )
    expect(region('Exactly what is sent').textContent).toBe(
      JSON.stringify({ text: 'odd shape' }, null, 2),
    )
    expect(screen.queryByText(/full action/i)).toBeNull()
  })

  it('keeps the exact JSON behind a disclosure', () => {
    show({ markdown: 'hello' })
    fireEvent.click(screen.getByText('Show full action (JSON)'))
    expect(region('Full action (JSON)').textContent).toContain('"markdown": "hello"')
  })

  it('keeps the raw destination visible for an action without a lead sentence', () => {
    show({}, {
      contract: 'slack.post_message',
      content: {
        destination: { channel: '#c' },
        payload: { contract: 'slack.post_message', input: { text: 'hi' } },
        evidence: {},
      },
    } as unknown as Partial<WorkflowApproval>)
    expect(screen.getByText('#c', { selector: 'span' })).toBeInTheDocument()
  })
})

describe('a field the contract declares as Markdown', () => {
  const declared = { markdown_fields: ['markdown'] } as Partial<WorkflowApproval>

  it('shows a rendered preview first and the exact text one click away', () => {
    const text = '# Staged prices\n\n**Rule:** list = cost ÷ 0.7576'
    show({ markdown: text, note: 'n' }, declared)
    expect(screen.getByText('Staged prices', { selector: 'strong' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Markdown' })).toBeNull()
    fireEvent.click(screen.getByRole('radio', { name: 'Exact text' }))
    expect(region('Markdown').textContent).toBe(text)
  })

  it('renders HTML in the preview as text, never as markup', () => {
    const { container } = show(
      { markdown: '<table><tr><td>1</td></tr></table>', note: 'n' },
      declared,
    )
    expect(container.querySelector('table')).toBeNull()
    expect(container.textContent).toContain('<table><tr><td>1</td></tr></table>')
  })

  it('keeps the invisible-characters warning above either view', () => {
    show({ markdown: 'pay\u202E 100' }, declared)
    expect(screen.getAllByText('Contains invisible characters').length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('radio', { name: 'Exact text' }))
    expect(screen.getAllByText('Contains invisible characters').length).toBeGreaterThan(0)
  })
})

describe('invisible characters', () => {
  it('detects and writes out invisible and bidirectional characters', () => {
    expect(hasHiddenChars('a​b')).toBe(true)
    expect(hasHiddenChars('a‮b')).toBe(true)
    expect(hasHiddenChars('a⁦b')).toBe(true)
    expect(hasHiddenChars('tab\there \n  ')).toBe(false)
    expect(escapeHidden('a​b‮')).toBe('a\\u200Bb\\u202E')
  })

  it('warns and shows an escaped view next to the original', () => {
    const text = 'pay‮ 100​ now'
    show({ markdown: text })
    expect(screen.getAllByText('Contains invisible characters').length).toBeGreaterThan(0)
    expect(region('Markdown').textContent).toBe(text)
    expect(region('Markdown with codes').textContent).toBe('pay\\u202E 100\\u200B now')
  })
})

describe('hidden characters in structured values and by Unicode policy', () => {
  it('flags a hidden character inside an array and escapes the JSON view', () => {
    show({ questions: ['Approve transfer to ac\u200Bcount 123?'] })
    expect(screen.getAllByText('Contains invisible characters').length).toBeGreaterThan(0)
    expect(region('Questions with codes').textContent).toContain('ac\\u200Bcount')
  })

  it('flags a hidden character inside the unknown-shape fallback', () => {
    show(
      {},
      {
        content: { destination: { c: 'x' }, payload: { text: 'a\u200Bb' }, evidence: {} },
      },
    )
    expect(screen.getAllByText('Contains invisible characters').length).toBeGreaterThan(0)
    expect(region('Exactly what is sent with codes').textContent).toContain('a\\u200Bb')
  })

  it('flags U+061C, U+034F and supplementary tag characters', () => {
    expect(hasHiddenChars('Transfer \u061C-123')).toBe(true)
    expect(hasHiddenChars('ac\u034Fcount')).toBe(true)
    expect(hasHiddenChars('a\u{E0041}b')).toBe(true)
    expect(hasHiddenChars('a\uFE0Fb')).toBe(true)
    expect(hasHiddenChars('a\u3164b')).toBe(true)
    expect(escapeHidden('a\u{E0041}')).toBe('a\\u{E0041}')
  })

  it('tells a real hidden character from literal escape text', () => {
    expect(escapeHidden('A\u200BB\\u200BC')).not.toBe(escapeHidden('A\\u200BB\u200BC'))
    expect(escapeHidden('A\u200BB\\u200BC')).toBe('A\\u200BB\\\\u200BC')
  })

  it('writes the full path with the original keys', () => {
    show({ markdown: '100' }, {
      origins: [
        {
          field: 'markdown',
          declared: true,
          truncated: false,
          sources: [
            { kind: 'step', step: 'costs', path: ['output', 'Gross_USD'], producer: 'tool' },
          ],
        },
      ],
    } as unknown as Partial<WorkflowApproval>)
    expect(screen.getByText('from step Costs')).toHaveAttribute(
      'title',
      expect.stringContaining('output › Gross_USD'),
    )
  })

  it('says so when an action has no fields', () => {
    show({})
    expect(screen.getByText('Nothing is sent: this action has no fields')).toBeInTheDocument()
  })
})

describe('huge content', () => {
  it('starts a 200,000 character field as a partial preview and expands it fully', () => {
    const text = 'x'.repeat(200_000)
    show({ markdown: text })
    expect(region('Markdown').textContent!.length).toBeLessThan(5000)
    expect(screen.getAllByText(/Partial preview/).length).toBeGreaterThan(0)
    fireEvent.click(
      screen.getAllByRole('button', { name: /Expand to read all 200,000 characters/ })[0]!,
    )
    expect(region('Markdown').textContent).toBe(text)
  })

  it('handles 500,000 characters, even with hidden characters, collapsed first', () => {
    const text = `${'y'.repeat(499_999)}\u200B`
    show({ markdown: text })
    expect(region('Markdown').textContent!.length).toBeLessThan(5000)
    expect(region('Markdown with codes').textContent!.length).toBeLessThan(5000)
    fireEvent.click(screen.getAllByRole('button', { name: /Expand to read all 500,000/ })[1]!)
    expect(region('Markdown').textContent).toBe(text)
  })
})

describe('where the values come from', () => {
  it('shows plain words once, with the full path available', () => {
    show({ markdown: 'x' }, {
      origins: [
        {
          field: 'markdown',
          declared: true,
          truncated: false,
          sources: [
            { kind: 'step', step: 'costs', path: ['output', 'rows', '0', '2'], producer: 'tool' },
            { kind: 'step', step: 'costs', path: ['output', 'rows', '1', '2'], producer: 'tool' },
          ],
        },
      ],
    } as unknown as Partial<WorkflowApproval>)
    const main = screen.getByText('from step Costs')
    expect(main).toHaveAttribute('title', expect.stringContaining('rows › 0 › 2'))
    expect(main.textContent).not.toContain(';')
    expect(main.textContent).not.toContain('›')
  })
})

describe('origin paths', () => {
  it('keeps a run input key named output and drops only a bare step output', () => {
    expect(originPath({ kind: 'run_input', path: ['output'] })).toBe('run_input: output')
    expect(originPath({ kind: 'step', step: 'costs', path: ['output'] })).toBe('')
    expect(originPath({ kind: 'step', step: 'costs', path: ['output', 'Gross_USD'] })).toBe(
      'step costs: output › Gross_USD',
    )
  })
})
