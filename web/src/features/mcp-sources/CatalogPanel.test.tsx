import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { McpSourcesApi } from './api'
import { CatalogPanel } from './CatalogPanel'
import type { CatalogEntry, DiscoveredTool, Group } from './types'

const entry = (patch: Partial<CatalogEntry>): CatalogEntry => ({
  slug: 'linear',
  name: 'Linear',
  category: 'Project Management',
  description: 'Issues and projects.',
  transport: 'http',
  endpoint: 'https://mcp.linear.app/mcp',
  auth_type: 'oauth',
  docs_url: 'https://linear.app/docs',
  connected: false,
  connected_source_id: null,
  connected_enabled: null,
  verified_note: null,
  ...patch,
})

const LINEAR = entry({})
const GITHUB = entry({
  slug: 'github',
  name: 'GitHub',
  category: 'Developer Tools',
  description: 'Repos, pull requests and issues.',
  endpoint: 'https://api.githubcopilot.com/mcp/',
  auth_type: 'bearer',
})
const FETCH = entry({
  slug: 'fetch',
  name: 'Fetch',
  category: 'Developer Tools',
  description: 'Reads public web pages.',
  endpoint: 'https://mcp.example.com/fetch',
  auth_type: 'none',
})
const NOTION = entry({
  slug: 'notion',
  name: 'Notion',
  category: 'Knowledge',
  description: 'Docs and wikis.',
  auth_type: 'oauth',
  connected: true,
  connected_source_id: 'src-notion',
  connected_enabled: true,
})

const READ_TOOL: DiscoveredTool = {
  name: 'list_issues',
  description: 'List issues',
  inputSchema: null,
  readOnly: true,
}
const WRITE_TOOL: DiscoveredTool = {
  name: 'create_issue',
  description: 'Create an issue',
  inputSchema: { type: 'object' },
  readOnly: false,
}
const GROUPS = [
  { id: 'g-all', name: 'Everyone' },
  { id: 'g-eng', name: 'Engineering' },
] as Group[]

type Client = {
  [K in keyof McpSourcesApi]: ReturnType<typeof vi.fn> & McpSourcesApi[K]
}

function fakeClient(patch: Partial<McpSourcesApi> = {}): Client {
  const base: McpSourcesApi = {
    list: vi.fn(async () => []),
    update: vi.fn(),
    remove: vi.fn(async () => undefined),
    catalog: vi.fn(async () => [LINEAR, GITHUB, FETCH, NOTION]),
    create: vi.fn(async () => 'new-id'),
    setSecret: vi.fn(async () => undefined),
    introspect: vi.fn(async () => [READ_TOOL, WRITE_TOOL]),
    registerTool: vi.fn(async () => undefined),
    groups: vi.fn(async () => GROUPS),
    grant: vi.fn(async () => ({ granted: 1, alreadyGranted: 0, total: 1, adminOnly: 1 })),
    registerOAuthClient: vi.fn(async () => undefined),
    setOAuthClient: vi.fn(async () => undefined),
  } as unknown as McpSourcesApi
  return { ...base, ...patch } as unknown as Client
}

const assign = vi.fn()

beforeEach(() => {
  assign.mockReset()
  vi.stubGlobal('location', { ...window.location, assign })
})
afterEach(() => vi.unstubAllGlobals())

function mount(client: Client) {
  const notify = vi.fn()
  const onClose = vi.fn()
  const onChanged = vi.fn(async () => undefined)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <CatalogPanel
        open
        onClose={onClose}
        client={client}
        brand="Agnes"
        notify={notify}
        onChanged={onChanged}
      />
    </QueryClientProvider>,
  )
  return { notify, onClose, onChanged }
}

const dialog = () => screen.getByRole('dialog')
const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }))

async function openForm(name: string) {
  await screen.findByRole('button', { name: `Connect ${name}` })
  await click(`Connect ${name}`)
}

describe('browsing the catalog', () => {
  it('lists every server with its category and how it signs in', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    expect(screen.getByText('GitHub')).toBeInTheDocument()
    expect(within(dialog()).getByText('API token')).toBeInTheDocument()
    expect(within(dialog()).getByText('No auth needed')).toBeInTheDocument()
    expect(within(dialog()).getAllByText('OAuth').length).toBeGreaterThan(0)
    expect(screen.getByText('4 servers')).toBeInTheDocument()
  })

  it('narrows by search on name, description and category', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    await userEvent.type(screen.getByLabelText('Search the catalog'), 'pull requests')
    expect(screen.getByText('GitHub')).toBeInTheDocument()
    expect(screen.queryByText('Linear')).toBeNull()
    expect(screen.getByText('1 of 4 servers')).toBeInTheDocument()
  })

  it('offers a custom server when nothing matches', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    await userEvent.type(screen.getByLabelText('Search the catalog'), 'zzzz')
    expect(screen.getByText(/No servers match "zzzz"/)).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: 'Add a custom MCP server' })
    for (const link of links) expect(link).toHaveAttribute('href', '/admin/mcp-sources/new')
  })

  it('always offers the custom-server door in the footer', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    expect(screen.getByRole('link', { name: 'Add a custom MCP server' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/new',
    )
  })

  it('shows a server that is already connected as a link, not a second Connect', async () => {
    mount(fakeClient())
    await screen.findByText('Notion')
    expect(screen.queryByRole('button', { name: 'Connect Notion' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Notion is connected, open it' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/src-notion',
    )
  })

  it('says so when the catalog cannot be loaded', async () => {
    mount(
      fakeClient({
        catalog: vi.fn(async () => {
          throw new Error('HTTP 500')
        }),
      }),
    )
    expect(await screen.findByText(/Failed to load the catalog: HTTP 500/)).toBeInTheDocument()
  })
})

describe('connecting a server that needs no credentials', () => {
  it('registers it, lets the admin pick tools, then groups', async () => {
    const client = fakeClient()
    const { notify, onClose, onChanged } = mount(client)
    await openForm('Fetch')
    expect(screen.getByText(/No credentials needed/)).toBeInTheDocument()
    await click('Connect')

    await screen.findByText('Fetch: choose tools')
    expect(client.create).toHaveBeenCalledWith({
      name: 'fetch',
      transport: 'http',
      url: 'https://mcp.example.com/fetch',
      enabled: true,
      scope: 'shared',
      auth_method: null,
    })
    expect(client.introspect).toHaveBeenCalledWith('new-id')
    expect(client.setSecret).not.toHaveBeenCalled()

    const read = screen.getByRole('checkbox', { name: /list_issues/ })
    const write = screen.getByRole('checkbox', { name: /create_issue/ })
    expect(read).toBeChecked()
    expect(write).not.toBeChecked()
    expect(screen.getByText('writes')).toBeInTheDocument()
    expect(screen.getByText('1 of 2 on')).toBeInTheDocument()

    await click('Continue')
    await screen.findByText('Fetch connected')
    expect(client.registerTool).toHaveBeenCalledTimes(1)
    expect(client.registerTool).toHaveBeenCalledWith('new-id', READ_TOOL)

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Engineering' }))
    await click('Grant access')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.grant).toHaveBeenCalledWith('new-id', 'g-eng')
    expect(notify).toHaveBeenCalledWith(
      'Fetch connected and shared with 1 group. 1 write tool stays admin-only until you allow it per tool.',
      'success',
    )
    expect(onChanged).toHaveBeenCalled()
  })

  it('turns every tool on or off together, never writes by accident', async () => {
    mount(fakeClient())
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('None')
    expect(screen.getByText('0 of 2 on')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: /create_issue/ }))
    expect(screen.getByText('1 of 2 on')).toBeInTheDocument()
    await click('Read-only tools')
    expect(screen.getByRole('checkbox', { name: /create_issue/ })).not.toBeChecked()
    expect(screen.getByRole('checkbox', { name: /list_issues/ })).toBeChecked()
  })

  it('keeps the source but registers nothing when every tool is left off', async () => {
    const client = fakeClient()
    const { notify, onClose } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('None')
    await click('Continue')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.registerTool).not.toHaveBeenCalled()
    expect(client.groups).not.toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(
      expect.stringContaining('no tools turned on yet'),
      'success',
    )
  })

  it('does not grant until a group is picked, and lets the admin skip', async () => {
    const client = fakeClient()
    const { notify, onClose } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    await screen.findByText('Fetch connected')
    await screen.findByRole('checkbox', { name: 'Everyone' })
    await click('Grant access')
    expect(await screen.findByText('Pick at least one group, or skip for now.')).toBeInTheDocument()
    expect(client.grant).not.toHaveBeenCalled()
    await click('Skip for now')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(notify).toHaveBeenCalledWith(expect.stringContaining('Give a group access'), 'success')
  })

  it('points at the Access page when no groups exist yet', async () => {
    mount(fakeClient({ groups: vi.fn(async () => []) }))
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    expect(await screen.findByText(/No groups exist yet/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open Access' })).toHaveAttribute(
      'href',
      '/admin/access',
    )
  })

  it('keeps the registration and says the test failed when the server cannot be reached', async () => {
    const client = fakeClient({
      introspect: vi.fn(async () => {
        throw new ApiError('connection refused', 502)
      }),
    })
    const { notify, onClose, onChanged } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(
      expect.stringContaining('connection test failed: connection refused'),
      'error',
    )
    expect(onChanged).toHaveBeenCalled()
  })

  it('says so when a connected server reports no tools', async () => {
    const { notify, onClose } = mount(fakeClient({ introspect: vi.fn(async () => []) }))
    await openForm('Fetch')
    await click('Connect')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(notify).toHaveBeenCalledWith(
      "Connected to Fetch, but it didn't report any tools.",
      'success',
    )
  })
})

describe('connecting a server that needs an API token', () => {
  it('refuses an empty token without creating anything', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await click('Connect')
    expect(await screen.findByText('Enter a token to continue.')).toBeInTheDocument()
    expect(client.create).not.toHaveBeenCalled()
  })

  it('stores the token in the vault before reading the tool list', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token'), '  ghp_secret  ')
    await click('Connect')
    await screen.findByText('GitHub: choose tools')
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'github', scope: 'shared', auth_method: 'bearer' }),
    )
    expect(client.setSecret).toHaveBeenCalledWith('new-id', 'ghp_secret')
    const order = [client.create, client.setSecret, client.introspect].map(
      (fn) => fn.mock.invocationCallOrder[0] ?? 0,
    )
    expect(order).toEqual([...order].sort((a, b) => a - b))
  })

  it('resumes the half-made source instead of creating a second one when saving the token fails', async () => {
    const setSecret = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('vault key not configured', 503))
      .mockResolvedValue(undefined)
    const client = fakeClient({ setSecret })
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token'), 'tok')
    await click('Connect')
    expect(await screen.findByText('vault key not configured')).toBeInTheDocument()
    await click('Connect')
    await screen.findByText('GitHub: choose tools')
    expect(client.create).toHaveBeenCalledTimes(1)
    expect(setSecret).toHaveBeenCalledTimes(2)
  })

  it('retries under another name when the first is taken', async () => {
    const create = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('name taken', 409))
      .mockResolvedValue('second-id')
    const client = fakeClient({ create })
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token'), 'tok')
    await click('Connect')
    expect(await screen.findByText(/A source named "github" already exists/)).toBeInTheDocument()
    expect(screen.getByText(/Retrying as "github_2"/)).toBeInTheDocument()
    await click('Connect')
    await screen.findByText('GitHub: choose tools')
    expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ name: 'github_2' }))
  })

  it('goes back to the catalog before anything exists', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await click('← All servers')
    await screen.findByText('Linear')
    expect(client.create).not.toHaveBeenCalled()
  })
})

describe('connecting a server that signs each person in with OAuth', () => {
  it('registers the OAuth client and offers to connect your own account', async () => {
    const client = fakeClient()
    const { onChanged } = mount(client)
    await openForm('Linear')
    expect(screen.getByText(/An OAuth token belongs to a person/)).toBeInTheDocument()
    await click('Connect')
    await screen.findByText('Linear registered')
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'linear', scope: 'per_user', auth_method: 'oauth' }),
    )
    expect(client.registerOAuthClient).toHaveBeenCalledWith('new-id')
    expect(client.introspect).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()

    await click('Connect your account')
    expect(assign).toHaveBeenCalledWith('/api/mcp/sources/new-id/oauth/authorize?origin=admin')
  })

  it('can be left for later, keeping the registration', async () => {
    const client = fakeClient()
    const { notify, onClose } = mount(client)
    await openForm('Linear')
    await click('Connect')
    await screen.findByText('Linear registered')
    await click('Done for now')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(expect.stringContaining('Linear registered'), 'success')
  })

  it('asks for the client details by hand when the server cannot register clients itself', async () => {
    const detail = {
      error: 'oauth_discovery_failed',
      message: 'oauth_discovery_failed: no registration_endpoint; configure PUT .../oauth/client',
      authorization_endpoint: 'https://as.example/authorize',
      token_endpoint: 'https://as.example/token',
      issuer: 'https://as.example',
    }
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError(JSON.stringify(detail), 502, [], detail)
      }),
    })
    mount(client)
    await openForm('Linear')
    await click('Connect')
    await screen.findByText('Linear: enter OAuth client details')

    expect(screen.getByLabelText('Authorization endpoint')).toHaveValue(
      'https://as.example/authorize',
    )
    expect(screen.getByLabelText('Token endpoint')).toHaveValue('https://as.example/token')
    expect(screen.getByLabelText('Issuer (optional)')).toHaveValue('https://as.example')

    await click('Save and continue')
    expect(
      await screen.findByText('Client ID, authorization endpoint and token endpoint are required.'),
    ).toBeInTheDocument()
    expect(client.setOAuthClient).not.toHaveBeenCalled()

    await userEvent.type(screen.getByLabelText('Client ID'), 'abc123')
    await click('Save and continue')
    await screen.findByText('Linear registered')
    expect(client.setOAuthClient).toHaveBeenCalledWith('new-id', {
      client_id: 'abc123',
      client_secret: '',
      authorization_endpoint: 'https://as.example/authorize',
      token_endpoint: 'https://as.example/token',
      issuer: 'https://as.example',
    })
  })

  it('removes the half-made source when the manual form is closed', async () => {
    const detail = { message: 'oauth_discovery_failed: no registration_endpoint (oauth/client)' }
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError(JSON.stringify(detail), 502, [], detail)
      }),
    })
    const { notify, onClose } = mount(client)
    await openForm('Linear')
    await click('Connect')
    await screen.findByText('Linear: enter OAuth client details')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(client.remove).toHaveBeenCalledWith('new-id'))
    expect(onClose).toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith("Linear wasn't kept.", 'success')
  })

  it('offers retry or removal, and a way to fix the public URL, when the OAuth client cannot be created', async () => {
    const reason =
      'no public URL is configured for this server. Set one at /admin/server-config (Server config, server.public_url), then retry.'
    const client = fakeClient({
      registerOAuthClient: vi
        .fn()
        .mockRejectedValueOnce(new ApiError(reason, 409, [], reason))
        .mockResolvedValue(undefined),
    })
    const { onClose } = mount(client)
    await openForm('Linear')
    await click('Connect')
    const alert = await screen.findByText(/OAuth client could not be created/)
    expect(alert.textContent).not.toContain('..')
    expect(alert.textContent).toContain('Remove and close to delete the incomplete registration')
    expect(screen.getByRole('link', { name: 'Open Server config' })).toHaveAttribute(
      'href',
      '/admin/server-config',
    )
    expect(screen.queryByRole('button', { name: '← All servers' })).toBeNull()

    await click('Connect')
    await screen.findByText('Linear registered')
    expect(client.create).toHaveBeenCalledTimes(1)
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.queryByRole('link', { name: 'Open Server config' })).toBeNull()
  })

  it('removes the unusable source when the failure is closed', async () => {
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError('public_url_unset', 409)
      }),
    })
    const { onClose } = mount(client)
    await openForm('Linear')
    await click('Connect')
    await screen.findByText(/OAuth client could not be created/)
    await click('Remove and close')
    await waitFor(() => expect(client.remove).toHaveBeenCalledWith('new-id'))
    expect(onClose).toHaveBeenCalled()
  })
})

describe('closing the panel', () => {
  it('keeps a source that already has working credentials', async () => {
    const client = fakeClient()
    const { onClose, onChanged } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()
  })

  it('does not touch the list when nothing was created', async () => {
    const client = fakeClient()
    const { onClose, onChanged } = mount(client)
    await screen.findByText('Linear')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onChanged).not.toHaveBeenCalled()
    expect(client.remove).not.toHaveBeenCalled()
  })
})
