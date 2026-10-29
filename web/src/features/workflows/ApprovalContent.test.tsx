import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApprovalDetail } from './ApprovalDecision'
import { actionLabel, approvalTitle, escapeHidden, hasHiddenChars } from './approvalContent'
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

  it('shows the plain label with the contract id on a secondary line', () => {
    show({ markdown: 'x' })
    expect(screen.getByText('Update an artifact')).toBeInTheDocument()
    expect(screen.getByText('artifact.update')).toBeInTheDocument()
  })
})

describe('exactly what is sent', () => {
  it('shows envelope input fields as rows and keeps the text exactly as stored', () => {
    const text = '  # Title\r\n\r\nline two 🚀  \n'
    show({ artifact: 'art-1', markdown: text, retries: 3 })
    expect(region('Markdown').textContent).toBe(text)
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('art-1', { selector: 'span' })).toBeInTheDocument()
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
    expect(region('To').textContent).toBe(JSON.stringify(['a@example.com', 'b@example.com'], null, 2))
  })

  it('falls back to the full JSON for an unknown shape', () => {
    show({}, {
      content: {
        destination: { channel: '#c' },
        payload: { text: 'odd shape' },
        evidence: {},
      },
    })
    expect(region('Exactly what is sent').textContent).toBe(
      JSON.stringify({ text: 'odd shape' }, null, 2),
    )
    expect(screen.queryByRole('button', { name: /full action/i })).toBeNull()
  })

  it('keeps the exact JSON behind a disclosure', () => {
    show({ markdown: 'hello' })
    expect(screen.queryByRole('region', { name: 'Full action (JSON)' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show full action (JSON)' }))
    expect(region('Full action (JSON)').textContent).toContain('"markdown": "hello"')
  })

  it('keeps the raw destination visible', () => {
    show({ markdown: 'x' })
    expect(screen.getByText('art-1', { selector: 'span' })).toBeInTheDocument()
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
    expect(screen.getByText('Contains invisible characters')).toBeInTheDocument()
    expect(region('Markdown').textContent).toBe(text)
    expect(region('Markdown with codes').textContent).toBe('pay\\u202E 100\\u200B now')
  })
})

describe('huge content', () => {
  it('starts a 200,000 character field as a partial preview and expands it fully', () => {
    const text = 'x'.repeat(200_000)
    show({ markdown: text })
    expect(region('Markdown').textContent!.length).toBeLessThan(5000)
    expect(screen.getByText(/Partial preview/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Expand to read all 200,000 characters/ }))
    expect(region('Markdown').textContent).toBe(text)
    expect(screen.queryByText(/Partial preview/)).toBeNull()
  })
})

describe('where the values come from', () => {
  it('shows plain words once, with the full path available', () => {
    show(
      { markdown: 'x' },
      {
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
      } as unknown as Partial<WorkflowApproval>,
    )
    const main = screen.getByText('from step Costs')
    expect(main).toHaveAttribute('title', expect.stringContaining('rows › 0 › 2'))
    expect(main.textContent).not.toContain(';')
    expect(main.textContent).not.toContain('›')
  })
})
