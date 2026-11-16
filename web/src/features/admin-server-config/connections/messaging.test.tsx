import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { messagingModules } from './messaging'
import { ConnectionTestsProvider } from './shared'

const ok = (data?: unknown) => ({ data, response: { ok: true, status: 200 } })
const fail = (status: number, detail: string) => ({
  error: { detail },
  response: { ok: false, status },
})

const data = {
  areas: [],
  settings: [],
  cards: [
    {
      card_id: 'slack-secrets-section',
      title: 'Slack bot secrets',
      area: 'integrations',
      group: 'Slack',
      items: [],
      href: '/classic#slack',
    },
  ],
} as unknown as SettingsResponse

const client = {
  connectionTests: vi.fn().mockResolvedValue({ results: {} }),
  recordConnectionTest: vi.fn().mockResolvedValue(undefined),
} as unknown as ServerConfigApi

const slack = (bot: string, signing = 'unset', app = 'unset') => ({
  secrets: [
    { name: 'SLACK_BOT_TOKEN', source: bot, has_value: bot !== 'unset' },
    { name: 'SLACK_APP_TOKEN', source: app, has_value: app !== 'unset' },
    { name: 'SLACK_SIGNING_SECRET', source: signing, has_value: signing !== 'unset' },
  ],
})
const jira = {
  secrets: [
    { name: 'api_token', source: 'env', has_value: true, usable: true },
    { name: 'webhook_secret', source: 'unset', has_value: false, usable: false },
  ],
  settings: [{ name: 'domain', source: 'config' }],
}
const support = (source = 'unset') => ({
  min_length: 32,
  secrets: [
    {
      name: 'AGNES_SUPPORT_INTAKE_SECRET',
      source,
      has_value: source !== 'unset',
      usable: source !== 'unset',
    },
    { name: 'AGNES_SUPPORT_PUSH_SECRET', source: 'unset', has_value: false, usable: false },
  ],
  inbound: { mode: 'push' },
})

function mount(api: Record<string, unknown>) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ConnectionTestsProvider client={client}>
        {messagingModules.map((m, i) => (
          <div key={i}>{m.render({ data, client, api: api as never })}</div>
        ))}
      </ConnectionTestsProvider>
    </QueryClientProvider>,
  )
}

function apiFor(over: Record<string, unknown> = {}) {
  const GET = vi.fn((path: string) =>
    Promise.resolve(
      path.includes('slack')
        ? ok(slack('vault', 'vault'))
        : path.includes('jira')
          ? ok(jira)
          : ok(support()),
    ),
  )
  return {
    GET,
    PUT: vi.fn().mockResolvedValue(ok()),
    DELETE: vi.fn().mockResolvedValue(ok()),
    ...over,
  }
}

async function open(cardId: string) {
  const toggle = await waitFor(() =>
    within(document.getElementById(cardId) as HTMLElement).getByRole('button', {
      name: /^(Set up|Manage)$/,
    }),
  )
  await userEvent.click(toggle)
}

async function saveKey(label: string, value: string) {
  const input = await screen.findByLabelText(label)
  await userEvent.type(input, value)
  const row = input.closest('.connection__key') as HTMLElement
  await userEvent.click(within(row).getByRole('button', { name: /Save key|Replace key/ }))
}

describe('messaging connections', () => {
  it('never reads saved secrets as working, and flags a half-filled service', async () => {
    mount(apiFor())
    expect(await screen.findByText('Key saved, not tested')).toBeInTheDocument()
    expect(screen.getByText('Missing the webhook secret')).toBeInTheDocument()
    expect(screen.getByText('Not set up')).toBeInTheDocument()
    expect(screen.queryByText('Working')).toBeNull()
    for (const id of ['slack', 'jira', 'support'])
      expect(document.querySelectorAll(`#card-${id}-secrets-section`)).toHaveLength(1)
  })

  it('saves a Slack token and removes a stored one after confirmation', async () => {
    const api = apiFor()
    mount(api)
    await open('card-slack-secrets-section')
    await saveKey('Bot token', 'xoxb-1')
    expect(await screen.findAllByText(/Saved\. It is used/)).not.toHaveLength(0)
    expect(api.PUT).toHaveBeenCalledWith('/api/admin/slack-secrets/{name}', {
      params: { path: { name: 'SLACK_BOT_TOKEN' } },
      body: { value: 'xoxb-1' },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Remove Bot token…' }))
    const dialog = await waitFor(() => {
      const open = screen.queryByRole('dialog')
      expect(open).not.toBeNull()
      return open as HTMLElement
    })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove key' }))
    await screen.findAllByText('Removed.')
    expect(api.DELETE).toHaveBeenCalledWith('/api/admin/slack-secrets/{name}', {
      params: { path: { name: 'SLACK_BOT_TOKEN' } },
    })
  })

  it('locks a secret that comes from the environment and says who to ask', async () => {
    const api = apiFor({
      GET: vi.fn(() => Promise.resolve(ok(support('env')))),
    })
    mount(api)
    expect(
      (await screen.findAllByText(/Set on the server \(AGNES_SUPPORT_INTAKE_SECRET\)/)).length,
    ).toBe(1)
  })

  it('warns while pulling support changes fails, without asking for a push secret', async () => {
    const pulling = {
      ...support('vault'),
      inbound: {
        mode: 'pull',
        last_success_at: null,
        last_error: 'The support tracker refused the intake secret.',
        last_error_at: '2026-11-13T10:00:00+00:00',
      },
    }
    mount(apiFor({ GET: vi.fn(() => Promise.resolve(ok(pulling))) }))
    expect(
      await screen.findByText('The support tracker refused the intake secret.'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Missing the push secret')).toBeNull()
  })

  it('refuses a support secret that is too short before calling the server', async () => {
    const api = apiFor()
    mount(api)
    await open('card-support-secrets-section')
    await saveKey('Intake secret', 'short')
    expect(await screen.findByText(/at least 32 characters/)).toBeInTheDocument()
    expect(api.PUT).not.toHaveBeenCalled()
  })

  it('explains a missing vault key in plain words', async () => {
    const api = apiFor({
      PUT: vi.fn().mockResolvedValue(fail(409, 'vault_key_not_configured: set AGNES_VAULT_KEY')),
    })
    mount(api)
    await saveKey('API token', 'abc')
    expect(await screen.findByText(/no vault key/)).toBeInTheDocument()
  })

  it('shows a calm note instead of an error when Postgres is required', async () => {
    mount(
      apiFor({
        GET: vi.fn(() => Promise.resolve(fail(501, 'RequiresPostgresBackend: requires postgres'))),
      }),
    )
    await waitFor(() =>
      expect(
        screen.getAllByText(/available on servers that use the Postgres database/),
      ).toHaveLength(3),
    )
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
