import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from '../../patterns/toast'
import { ImportDialog } from './ImportDialog'
import { RemoveSourceDialog } from './RemoveSourceDialog'

interface Call {
  method: string
  path: string
  body: Record<string, unknown> | null
}

const calls: Call[] = []
let answers: (call: Call) => { status: number; body: unknown }

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const text = typeof init?.body === 'string' ? init.body : ''
    const call: Call = {
      method: init?.method ?? 'GET',
      path: url.pathname,
      body: text ? (JSON.parse(text) as Record<string, unknown>) : null,
    }
    calls.push(call)
    const answer = answers(call)
    return json(answer.status, answer.body)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function mount(node: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={queryClient}>{node}</QueryClientProvider>)
}

const DRY_RUN = {
  source: 'hr',
  dry_run: true,
  would_add: 2,
  would_remove: 1,
  would_keep: 5,
  unmatched_count: 0,
  would_add_emails: ['eve@example.com', 'fay@example.com'],
  would_remove_emails: ['dan@example.com'],
  would_add_truncated: false,
  would_remove_truncated: false,
}

const IMPORTED = {
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 7,
  matched_count: 5,
  unmatched_count: 2,
  kind: 'import',
  unmatched_emails: [],
  added_count: 2,
  kept_count: 5,
  removed_count: 1,
  removed_emails: ['dan@example.com'],
  removed_truncated: false,
  dry_run: false,
}

async function nameSource() {
  await userEvent.type(document.getElementById('dir-import-source') as HTMLInputElement, 'hr')
}

async function chooseFile() {
  await nameSource()
  const file = new File(['email,name\neve@example.com,Eve\n'], 'hr.csv', { type: 'text/csv' })
  await userEvent.upload(document.getElementById('dir-import-file') as HTMLInputElement, file)
}

describe('ImportDialog', () => {
  it('asks the server what would change and writes nothing until Confirm', async () => {
    answers = (call) =>
      call.body?.dry_run === true ? { status: 200, body: DRY_RUN } : { status: 200, body: IMPORTED }
    const success = vi.spyOn(toast, 'success').mockImplementation(() => undefined as never)
    const onClose = vi.fn()
    mount(<ImportDialog onClose={onClose} />)

    await chooseFile()
    await userEvent.click(screen.getByRole('button', { name: 'Review import' }))

    await screen.findByText('Replace hr?')
    expect(screen.getByText(/dan@example\.com/)).toBeInTheDocument()
    expect(screen.getByText(/eve@example\.com, fay@example\.com/)).toBeInTheDocument()
    expect(calls.map((call) => call.body?.dry_run)).toEqual([true])

    await userEvent.click(screen.getByRole('button', { name: 'Replace hr' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls.map((call) => call.body?.dry_run)).toEqual([true, false])
    const message = String(success.mock.calls[0]?.[0])
    expect(message).toContain('2 people added')
    expect(message).toContain('1 removed (dan@example.com)')
    expect(message).toContain('5 kept')
  })

  it('Cancel after the review writes nothing', async () => {
    answers = () => ({ status: 200, body: DRY_RUN })
    const onClose = vi.fn()
    mount(<ImportDialog onClose={onClose} />)
    await chooseFile()
    await userEvent.click(screen.getByRole('button', { name: 'Review import' }))
    await screen.findByText('Replace hr?')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls.every((call) => call.body?.dry_run === true)).toBe(true)
  })

  it('shows the server message for a file that names nobody', async () => {
    answers = () => ({
      status: 409,
      body: {
        detail: {
          error: 'directory_import_empty',
          message: 'No row names a person with an email, so importing would remove everyone.',
        },
      },
    })
    mount(<ImportDialog onClose={vi.fn()} />)
    await nameSource()
    const file = new File(['email,name\n'], 'empty.csv', { type: 'text/csv' })
    await userEvent.upload(document.getElementById('dir-import-file') as HTMLInputElement, file)
    await userEvent.click(screen.getByRole('button', { name: 'Review import' }))
    expect(await screen.findByText(/No row names a person with an email/)).toBeInTheDocument()
    expect(calls[0]?.body?.rows).toEqual([])
  })
})

describe('RemoveSourceDialog', () => {
  it('says how many leave, then names who left', async () => {
    answers = () => ({
      status: 200,
      body: {
        source: 'lms',
        removed_count: 3,
        removed_emails: ['a@x.io', 'b@x.io', 'c@x.io'],
        removed_truncated: false,
      },
    })
    const success = vi.spyOn(toast, 'success').mockImplementation(() => undefined as never)
    const onClose = vi.fn()
    mount(<RemoveSourceDialog source="lms" people={3} onClose={onClose} />)
    expect(screen.getByText(/3 people leave the directory/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove lms' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls[0]).toMatchObject({ method: 'DELETE', path: '/api/admin/directory/sources/lms' })
    expect(String(success.mock.calls[0]?.[0])).toContain('a@x.io, b@x.io, c@x.io')
  })
})
