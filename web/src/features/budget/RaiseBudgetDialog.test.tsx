import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { budgetWorkflowStep } from '../workflows/RunDetail'
import type { WorkflowShow } from '../workflows/types'
import { RaiseBudgetDialog, type BudgetWorkflowStep } from './RaiseBudgetDialog'

const STEP: BudgetWorkflowStep = {
  workflowId: 'wf-1',
  stepName: 'summarizer',
  stepTitle: 'Summarizer',
  stepUsd: 1,
  stepDefaultUsd: 1,
  workflowUsd: null,
  headVersion: 5,
  activates: false,
  newerDraft: true,
  canSave: true,
  ownerName: 'Olga',
  activeActivationId: 'act-1',
}

const reply = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })

afterEach(() => vi.unstubAllGlobals())

describe('raising a step budget while a newer draft exists', () => {
  it('saves a new version and never activates it', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
      calls.push(`${req.method} ${path}`)
      if (path.endsWith('/edits/preview'))
        return reply({ valid: true, errors: [], yaml: 'name: x', base_version: 5 })
      if (path.endsWith('/versions'))
        return reply({ artifact_id: 'wf-1', digest: 'd', version_number: 6, warnings: [] })
      return reply({})
    })
    const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <RaiseBudgetDialog
          api={createApiClient('csrf', 'http://localhost')}
          open
          onClose={() => {}}
          stop={null}
          agentId={null}
          step={STEP}
        />
      </QueryClientProvider>,
    )
    expect(screen.getByText(/leaves the active version as it is/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('New budget (USD)'), { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save version 6' }))
    await waitFor(() => expect(calls).toContain('POST /api/workflows/wf-1/versions'))
    expect(calls.some((c) => c.endsWith('/activation'))).toBe(false)
  })
})

describe('raising a step budget on an active version with disclosures', () => {
  const run = async (reusable: string[]) => {
    const bodies: Record<string, unknown> = {}
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
      if (req.method === 'POST') bodies[path] = await req.json().catch(() => null)
      if (path.endsWith('/edits/preview'))
        return reply({ valid: true, errors: [], yaml: 'name: x', base_version: 5 })
      if (path.endsWith('/versions'))
        return reply({ artifact_id: 'wf-1', digest: 'd', version_number: 6, warnings: [] })
      if (path.endsWith('/readiness'))
        return reply({
          disclosure: { acknowledgements: [{ acknowledgement_id: 'a1', text: 'Sends data' }] },
          reusable_acknowledgements: reusable,
        })
      return reply({})
    })
    const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <RaiseBudgetDialog
          api={createApiClient('csrf', 'http://localhost')}
          open
          onClose={() => {}}
          stop={null}
          agentId={null}
          step={{ ...STEP, activates: true, newerDraft: false }}
        />
      </QueryClientProvider>,
    )
    fireEvent.change(screen.getByLabelText('New budget (USD)'), { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save version 6 and activate' }))
    await waitFor(() => expect(bodies['/api/workflows/wf-1/versions']).toBeDefined())
    return bodies
  }

  it('submits the reusable acknowledgements with the activation', async () => {
    const bodies = await run(['a1'])
    await waitFor(() => expect(bodies['/api/workflows/wf-1/activation']).toBeDefined())
    expect(bodies['/api/workflows/wf-1/activation']).toMatchObject({
      version: 6,
      acknowledged: ['a1'],
      expected_active_activation_id: 'act-1',
    })
  })

  it('saves without activating when an acknowledgement is new', async () => {
    const bodies = await run([])
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(bodies['/api/workflows/wf-1/activation']).toBeUndefined()
  })
})

describe('the budget raise built from a failed run', () => {
  const definition = { do: [{ summarizer: { agent: 'default', task: 'Sum up' } }] }
  const showWith = (active: number) =>
    ({
      artifact_id: 'wf-1',
      instance: false,
      can_manage: true,
      active_version: active,
      active_activation_id: 'act-1',
      versions: [{ version_number: 5, definition }],
      version: { version_number: active, definition },
    }) as unknown as WorkflowShow
  const build = (active: number) =>
    budgetWorkflowStep(
      showWith(active),
      { step_path: 'summarizer' } as never,
      { stepUsd: 1, stepDefaultUsd: 1 } as never,
      new Map(),
      true,
      'Olga',
    )

  it('activates only when the newest version is the active one', () => {
    expect(build(4)).toMatchObject({ headVersion: 5, activates: false, newerDraft: true })
    expect(build(5)).toMatchObject({ headVersion: 5, activates: true, newerDraft: false })
  })
})
