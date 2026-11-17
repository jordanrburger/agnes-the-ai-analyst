import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from '../../patterns/toast'
import { ImportWizard } from './ImportWizard'

interface Call {
  method: string
  path: string
  body: Record<string, unknown> | null
}

const calls: Call[] = []

const GUARD = {
  code: 'mass_removal',
  accept: 'mass_removal',
  message: 'Importing this would remove 53 of 65 people the source holds.',
  detail: {},
}

function plan(guards: unknown[]) {
  return {
    plan_id: 'p1',
    source: 'hr',
    mode: 'replace',
    status: 'planned',
    base_version: 1,
    created_at: '2026-11-14T08:00:00Z',
    expires_at: '2026-11-15T08:00:00Z',
    channel: 'web',
    no_change: false,
    summary: {
      mode: 'replace',
      added: 1,
      changed: 0,
      removed: 53,
      unchanged: 11,
      without_account: 0,
      columns: { email: 'email', name: 'name' },
      unmapped_columns: ['Cost centre'],
    },
    guards,
    notices: [],
    changes: [
      {
        email: 'eve@example.com',
        kind: 'added',
        has_account: true,
        fields: { name: { before: null, after: 'Eve' } },
      },
    ],
    has_more_changes: false,
  }
}

let guards: unknown[] = []

beforeEach(() => {
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const text = typeof init?.body === 'string' ? init.body : ''
    calls.push({
      method: init?.method ?? 'GET',
      path: url.pathname,
      body: text ? (JSON.parse(text) as Record<string, unknown>) : null,
    })
    const applied = url.pathname.endsWith('/apply')
    const body = applied ? { ...plan(guards), status: 'applied' } : plan(guards)
    return new Response(JSON.stringify(body), {
      status: url.pathname.endsWith('/imports') && init?.method === 'POST' ? 201 : 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('ImportWizard', () => {
  it('uploads the raw file, holds the apply until a guard is accepted and then applies with it', async () => {
    guards = [GUARD]
    const success = vi.spyOn(toast, 'success').mockImplementation(() => undefined as never)
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <ImportWizard open onOpenChange={() => {}} onRevert={() => {}} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.type(document.getElementById('dir-import-source') as HTMLInputElement, 'hr')
    const file = new File(['Email,Name,Cost centre\neve@example.com,Eve,7\n'], 'hr.csv', {
      type: 'text/csv',
    })
    await user.upload(document.getElementById('dir-import-file') as HTMLInputElement, file)
    await user.click(screen.getByRole('button', { name: 'Read the file' }))

    await screen.findByText('Cost centre')
    expect(calls[0]).toMatchObject({
      method: 'POST',
      path: '/api/admin/directory/sources/hr/imports',
    })
    expect(calls[0]?.body?.csv).toContain('Email,Name,Cost centre')
    await user.click(screen.getByRole('button', { name: 'Continue' }))

    await screen.findByText(/would remove 53 of 65/)
    await user.click(screen.getByRole('button', { name: 'Apply the import' }))
    expect(
      await screen.findByText('Tick Import anyway to apply this import, or cancel.'),
    ).toBeInTheDocument()
    expect(calls.some((call) => call.path.endsWith('/apply'))).toBe(false)

    await user.click(screen.getByRole('checkbox', { name: 'Import anyway' }))
    await user.click(screen.getByRole('button', { name: 'Apply the import' }))
    await waitFor(() => expect(success).toHaveBeenCalled())
    const apply = calls.find((call) => call.path.endsWith('/apply'))
    expect(apply?.body).toEqual({ accept: ['mass_removal'] })
    expect(await screen.findByRole('button', { name: 'Revert this import' })).toBeInTheDocument()
  })

  it('opens the Columns step when no header is recognised as the email and sends Not imported as null', async () => {
    const original = globalThis.fetch
    let first = true
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const body =
        typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null
      calls.push({
        method: init?.method ?? 'GET',
        path: new URL(String(input), 'http://localhost').pathname,
        body,
      })
      if (first) {
        first = false
        return new Response(
          JSON.stringify({
            detail: {
              error: 'import_email_column_missing',
              message: 'No column.',
              header: ['Login', 'Cost centre'],
            },
          }),
          { status: 422, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return original(input, init)
    })
    guards = []
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <ImportWizard open onOpenChange={() => {}} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await user.type(document.getElementById('dir-import-source') as HTMLInputElement, 'hr')
    const file = new File(['Login,Cost centre\neve@example.com,7\n'], 'hr.csv', {
      type: 'text/csv',
    })
    await user.upload(document.getElementById('dir-import-file') as HTMLInputElement, file)
    await user.click(screen.getByRole('button', { name: 'Read the file' }))

    await screen.findByText(/No column was recognised as the email address/)
    await user.click(screen.getByRole('combobox', { name: 'Field for Login' }))
    await user.click(await screen.findByRole('option', { name: 'Email' }))
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    await screen.findByLabelText('People in the import')
    const second = calls.filter(
      (call) => call.path.endsWith('/imports') && call.method === 'POST',
    )[1]
    expect(second?.body?.columns).toEqual({ Login: 'email', 'Cost centre': null })
  })

  it('says a missing source at its field and takes the source a JSON file names', async () => {
    guards = []
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <ImportWizard open onOpenChange={() => {}} />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    const field = document.getElementById('dir-import-source') as HTMLInputElement
    const input = document.getElementById('dir-import-file') as HTMLInputElement
    await user.upload(
      input,
      new File(['Email\neve@example.com\n'], 'people.csv', { type: 'text/csv' }),
    )
    await user.click(screen.getByRole('button', { name: 'Read the file' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/Name the source/)
    expect(screen.getAllByText(/Name the source/)).toHaveLength(1)
    expect(calls).toHaveLength(0)

    const json = JSON.stringify({ source: 'crm', rows: [{ email: 'eve@example.com' }] })
    await user.upload(input, new File([json], 'people.json', { type: 'application/json' }))
    await waitFor(() => expect(field.value).toBe('crm'))
    expect(screen.queryByText(/Name the source/)).toBeNull()
  })

  it('shows the revert plan for review, says later imports are discarded and applies only on the button', async () => {
    guards = []
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <ImportWizard
          open
          onOpenChange={() => {}}
          revert={{ source: 'hr', importId: 'i1', later: 2 }}
        />
      </QueryClientProvider>,
    )
    const user = userEvent.setup()
    await screen.findByText(/also discards the 2 later imports of hr/)
    expect(
      screen.getByText(/column map, stale limit and mass-removal limit of hr go back/),
    ).toBeTruthy()
    expect(calls[0]).toMatchObject({
      method: 'POST',
      path: '/api/admin/directory/sources/hr/imports/i1/revert',
    })
    expect(calls.some((call) => call.path.endsWith('/apply'))).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Apply the revert' }))
    await waitFor(() => expect(calls.some((call) => call.path.endsWith('/apply'))).toBe(true))
  })
})
