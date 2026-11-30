import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../../api/client'
import { connectionOptions, useBindingEditor } from './BindingsSection'

const SCHEMA = {
  properties: {
    bindings: {
      additionalProperties: { propertyNames: { enum: ['owner', 'agent', 'connection'] } },
    },
  },
}

const SOURCES = [
  { name: 'linear', display_name: 'Linear' },
  { name: 'slack', display_name: 'Slack workspace' },
  { name: 'old', display_name: 'Old', attention: 'no_longer_available' },
]

function Harness({ api }: { api: ApiClient }) {
  const editor = { apply: vi.fn(), applyTogether: (run: () => void) => run(), preview: null }
  const bindings = useBindingEditor({
    api,
    definition: { dsl: 1, workflow: 'w', bindings: {}, do: [] },
    editor: editor as never,
    isOwner: true,
    schema: SCHEMA,
  })
  return (
    <>
      <button
        type="button"
        onClick={() => bindings.tools.create(['connection'], () => {}, 'slack')}
      >
        open
      </button>
      {bindings.dialog}
    </>
  )
}

function mount(get: () => Promise<unknown>) {
  const api = { GET: vi.fn(get) } as unknown as ApiClient
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Harness api={api} />
    </QueryClientProvider>,
  )
}

describe('the connection of a new binding', () => {
  it('is picked from the connections the person can use, preselecting the suggested one', async () => {
    mount(async () => ({
      data: { sources: SOURCES },
      response: new Response(null, { status: 200 }),
    }))
    await userEvent.click(screen.getByRole('button', { name: 'open' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add a binding' })
    expect(await within(dialog).findByRole('combobox', { name: /Connection/ })).toHaveTextContent(
      'Slack workspace',
    )
    expect(within(dialog).getByRole('textbox', { name: /Name/ })).toHaveValue('slack')
  })

  it('shows a plain line with a link, no text field and a disabled Add it, when there is none', async () => {
    mount(async () => ({ data: { sources: [] }, response: new Response(null, { status: 200 }) }))
    await userEvent.click(screen.getByRole('button', { name: 'open' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add a binding' })
    expect(await within(dialog).findByText(/You have no connection you can use yet/)).toBeVisible()
    expect(within(dialog).queryByRole('textbox', { name: /Connection/ })).toBeNull()
    expect(within(dialog).getByRole('link', { name: /Open Connections/ })).toHaveAttribute(
      'href',
      '/settings/connections',
    )
    expect(within(dialog).getByRole('button', { name: 'Add it' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('falls back to a text field when the connections cannot be loaded', async () => {
    mount(async () => ({
      error: { detail: 'down' },
      response: new Response(null, { status: 500 }),
    }))
    await userEvent.click(screen.getByRole('button', { name: 'open' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add a binding' })
    expect(await within(dialog).findByRole('textbox', { name: /Connection/ })).toHaveValue('')
  })

  it('leaves out connections that are no longer available and finds the suggestion by name', () => {
    const found = connectionOptions(SOURCES, 'Slack')
    expect(found.options.map((option) => option.value)).toEqual(['linear', 'slack'])
    expect(found.suggested).toBe('slack')
    expect(connectionOptions(SOURCES, 'jira').suggested).toBe('')
  })
})
