import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { WorkflowsApi } from './api'
import { takeFirstAsk } from './designer'
import { NewWorkflowDialog } from './NewWorkflowDialog'

const navigate = vi.hoisted(() => vi.fn())

vi.mock('@tanstack/react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-router')>()),
  useNavigate: () => navigate,
}))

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

function mount(
  create = vi.fn(() => Promise.resolve({ artifact_id: 'wf-new', version_number: 1 })),
  instance = false,
) {
  const onClose = vi.fn()
  const client = {
    templates: () => Promise.resolve({ templates: TEMPLATES }),
    template: () => new Promise(() => {}),
    create,
  } as unknown as WorkflowsApi
  render(
    <QueryClientProvider client={new QueryClient()}>
      <NewWorkflowDialog open client={client} onClose={onClose} instance={instance} />
    </QueryClientProvider>,
  )
  return { create, onClose }
}

const describeIt = (value: string) =>
  fireEvent.change(screen.getByLabelText('What should happen, and when?'), {
    target: { value },
  })

beforeEach(() => {
  navigate.mockClear()
  takeFirstAsk('wf-new')
})

describe('NewWorkflowDialog', () => {
  it('takes back the typing when focus slipped out of the dialog, so no keys reach the page', () => {
    mount()
    const field = screen.getByLabelText('What should happen, and when?')
    ;(document.activeElement as HTMLElement | null)?.blur()
    fireEvent.keyDown(document.body, { key: 'f' })
    expect(document.activeElement).toBe(field)
  })

  it('creates an empty workflow from the description and opens it with the designer', async () => {
    const { create, onClose } = mount()
    expect(screen.getByRole('button', { name: 'Start' })).toHaveAttribute('aria-disabled', 'true')
    describeIt('Every Monday, tell finance which cloud services cost more')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(navigate).toHaveBeenCalled())
    expect(create).toHaveBeenCalledWith(
      'workflow: "every-monday-tell-finance-which-cloud-services-cost-more"\n' +
        'goal: "Every Monday, tell finance which cloud services cost more"\n' +
        'trigger: manual\ndo: []\n',
      'Every Monday, tell finance which cloud services cost more',
      false,
    )
    expect(navigate).toHaveBeenCalledWith({ href: '/workflows/wf-new' })
    expect(onClose).toHaveBeenCalled()
    expect(takeFirstAsk('wf-new')).toBe('Every Monday, tell finance which cloud services cost more')
  })

  it('hands the designer the chosen example and the typed text', async () => {
    const { create } = mount()
    const beta = await screen.findByRole('button', { name: 'Beta' })
    expect(screen.queryByRole('button', { name: 'Alpha' })).toBeNull()
    fireEvent.click(beta)
    expect(beta).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Beta summary')).toBeTruthy()
    describeIt('for finance')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(navigate).toHaveBeenCalled())
    expect(create).toHaveBeenCalledWith(
      'workflow: "beta"\ngoal: "Beta summary"\ntrigger: manual\ndo: []\n',
      'Beta',
      false,
    )
    const ask = takeFirstAsk('wf-new')
    expect(ask).toContain('workflow template b')
    expect(ask).toContain('for finance')
  })

  it('says nothing was created when saving fails and stays open', async () => {
    const { onClose } = mount(vi.fn(() => Promise.reject(new ApiError('x', 500, [], {}))))
    describeIt('weekly check')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText(/Nothing was created/)).toBeTruthy()
    expect(navigate).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('picks a template from all templates and keeps the typed text', async () => {
    mount()
    describeIt('keep me')
    fireEvent.click(await screen.findByRole('button', { name: 'All 5 templates' }))
    fireEvent.click(screen.getByRole('radio', { name: /Epsilon/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Use this template' }))
    expect(screen.getByRole('button', { name: 'Epsilon' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByLabelText('What should happen, and when?')).toHaveValue('keep me')
  })

  it('creates an empty service workflow without templates and opens it with the designer', async () => {
    const { create } = mount(undefined, true)
    expect(screen.getByRole('heading', { name: 'New service workflow' })).toBeTruthy()
    expect(screen.queryByText('Or start from an example')).toBeNull()
    fireEvent.change(screen.getByLabelText('What should it do, and when?'), {
      target: { value: 'Every night, run the sync job of the Sales app' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(navigate).toHaveBeenCalled())
    expect(create).toHaveBeenCalledWith(
      'workflow: "every-night-run-the-sync-job-of-the-sales-app"\n' +
        'goal: "Every night, run the sync job of the Sales app"\n' +
        'trigger: manual\ndo: []\n',
      'Every night, run the sync job of the Sales app',
      true,
    )
    expect(navigate).toHaveBeenCalledWith({ href: '/admin/service-workflows/wf-new' })
    expect(takeFirstAsk('wf-new')).toBe('Every night, run the sync job of the Sales app')
  })

  it('offers no YAML or app job way in', async () => {
    mount()
    await screen.findByRole('button', { name: 'Beta' })
    expect(screen.queryByRole('button', { name: 'Write YAML instead' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Run an app job' })).toBeNull()
  })
})
