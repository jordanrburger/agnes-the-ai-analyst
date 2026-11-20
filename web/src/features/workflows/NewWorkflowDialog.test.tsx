import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { WorkflowsApi } from './api'
import { NewWorkflowDialog } from './NewWorkflowDialog'

const navigate = vi.hoisted(() => vi.fn())
const seed = vi.hoisted(() => vi.fn((_email: string, _text: string) => true))

vi.mock('@tanstack/react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-router')>()),
  useNavigate: () => navigate,
}))
vi.mock('../chat/useComposerDraft', () => ({ seedNewChatDraft: seed }))

function template(id: string, title: string, available = true) {
  return {
    id,
    title,
    summary: `${title} summary`,
    department: 'Finance',
    available,
    missing: available ? [] : ['Slack'],
    actions: [],
  }
}

const TEMPLATES = [
  template('a', 'Alpha', false),
  template('b', 'Beta'),
  template('c', 'Gamma'),
  template('d', 'Delta'),
  template('e', 'Epsilon'),
]

function mount(canInstance = false) {
  const onWrite = vi.fn()
  const onInstance = vi.fn()
  const client = {
    templates: () => Promise.resolve({ templates: TEMPLATES }),
    template: () => new Promise(() => {}),
  } as unknown as WorkflowsApi
  render(
    <QueryClientProvider client={new QueryClient()}>
      <NewWorkflowDialog
        open
        client={client}
        email="a@example.com"
        canInstance={canInstance}
        onClose={vi.fn()}
        onWrite={onWrite}
        onInstance={onInstance}
      />
    </QueryClientProvider>,
  )
  return { onWrite, onInstance }
}

beforeEach(() => {
  navigate.mockClear()
  seed.mockClear()
})

describe('NewWorkflowDialog', () => {
  it('starts a chat from the typed text and a selected example chip', async () => {
    mount()
    const start = screen.getByRole('button', { name: 'Start' })
    expect(start).toHaveAttribute('aria-disabled', 'true')
    const beta = await screen.findByRole('button', { name: 'Beta' })
    expect(screen.queryByRole('button', { name: 'Alpha' })).toBeNull()
    fireEvent.click(beta)
    expect(beta).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Beta summary')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('What should happen, and when?'), {
      target: { value: 'for finance' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(seed).toHaveBeenCalledWith(
      'a@example.com',
      expect.stringContaining('workflow template b'),
    )
    expect(seed.mock.calls[0]?.[1]).toContain('for finance')
    expect(navigate).toHaveBeenCalledWith({ to: '/chat' })
    fireEvent.click(beta)
    expect(beta).toHaveAttribute('aria-pressed', 'false')
  })

  it('picks a template from all templates and keeps the typed text', async () => {
    mount()
    fireEvent.change(screen.getByLabelText('What should happen, and when?'), {
      target: { value: 'keep me' },
    })
    fireEvent.click(await screen.findByRole('button', { name: 'All 5 templates' }))
    fireEvent.click(screen.getByRole('radio', { name: /Epsilon/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Use this template' }))
    expect(screen.getByRole('button', { name: 'Epsilon' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByLabelText('What should happen, and when?')).toHaveValue('keep me')
  })

  it('writes YAML with the typed goal and shows the app job link only to admins', async () => {
    const { onWrite } = mount()
    expect(screen.queryByRole('button', { name: 'Run an app job' })).toBeNull()
    fireEvent.change(screen.getByLabelText('What should happen, and when?'), {
      target: { value: 'goal text' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Write YAML instead' }))
    expect(onWrite).toHaveBeenCalledWith('goal text')
  })

  it('offers the app job to admins', () => {
    const { onInstance } = mount(true)
    fireEvent.click(screen.getByRole('button', { name: 'Run an app job' }))
    expect(onInstance).toHaveBeenCalledWith('')
  })
})
