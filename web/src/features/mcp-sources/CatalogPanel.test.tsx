import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { McpSourcesApi } from './api'
import { CatalogPanel } from './CatalogPanel'
import type { CatalogEntry, DiscoveredTool, Group, MCPSource } from './types'

const entry = (patch: Partial<CatalogEntry>): CatalogEntry => ({
  slug: 'linear',
  name: 'Linear',
  category: 'Project Management',
  description: 'Issues and projects.',
  transport: 'http',
  endpoint: 'https://mcp.linear.app/mcp',
  auth_type: 'oauth',
  docs_url: 'https://linear.app/docs',
  has_icon: false,
  connected: false,
  connected_source_id: null,
  connected_enabled: null,
  verified_note: null,
  endpoint_params: [],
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
const SLACK = entry({
  slug: 'slack',
  name: 'Slack',
  category: 'Communication',
  description: 'Channels and messages.',
  auth_type: 'oauth',
  has_icon: true,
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
  { id: 'g-all', name: 'Everyone', is_system: true },
  { id: 'g-eng', name: 'Engineering' },
] as Group[]

const NOTION_SOURCE = {
  id: 'src-notion',
  name: 'notion',
  enabled: true,
  tool_count: 0,
  auth_method: 'oauth',
  has_vault_secret: false,
  url_policy_verdict: null,
} as unknown as MCPSource

type Client = {
  [K in keyof McpSourcesApi]: ReturnType<typeof vi.fn> & McpSourcesApi[K]
}

function fakeClient(patch: Partial<McpSourcesApi> = {}): Client {
  const base: McpSourcesApi = {
    list: vi.fn(async () => []),
    update: vi.fn(),
    remove: vi.fn(async () => undefined),
    catalog: vi.fn(async () => [LINEAR, GITHUB, FETCH, NOTION, SLACK]),
    create: vi.fn(async () => 'new-id'),
    setSecret: vi.fn(async () => undefined),
    introspect: vi.fn(async () => [READ_TOOL, WRITE_TOOL]),
    groups: vi.fn(async () => GROUPS),
    enable: vi.fn(async () => ({
      access: {},
      discovery: { attempted: true, listed: 2, registered: 2 },
      grants: { added: 2, removed: 0, updated: 0 },
    })),
    registerOAuthClient: vi.fn(async () => ({ source_id: 'new-id' })),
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

function mount(client: Client, sources: MCPSource[] = [], brand = 'Agnes') {
  const notify = vi.fn()
  const onClose = vi.fn()
  const onChanged = vi.fn(async () => undefined)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const panel = (open: boolean): ReactElement => (
    <QueryClientProvider client={queryClient}>
      <CatalogPanel
        open={open}
        onClose={onClose}
        client={client}
        brand={brand}
        sources={sources}
        notify={notify}
        onChanged={onChanged}
      />
    </QueryClientProvider>
  )
  const view = render(panel(true))
  return { notify, onClose, onChanged, setOpen: (open: boolean) => view.rerender(panel(open)) }
}

const dialog = () => screen.getByRole('dialog')
const click = (name: string | RegExp) => userEvent.click(screen.getByRole('button', { name }))

async function openForm(name: string) {
  await screen.findByRole('button', { name: `Connect ${name}` })
  await click(`Connect ${name}`)
}

function hold<T>() {
  let release: (value: T) => void = () => undefined
  const promise = new Promise<T>((resolve) => {
    release = resolve
  })
  return { promise, release }
}

describe('browsing the catalog', () => {
  it('lists every server with its category and how it signs in', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    expect(screen.getByText('GitHub')).toBeInTheDocument()
    expect(within(dialog()).getByText('API token')).toBeInTheDocument()
    expect(within(dialog()).getByText('No auth needed')).toBeInTheDocument()
    expect(within(dialog()).getAllByText('OAuth').length).toBeGreaterThan(0)
    expect(screen.getByText('5 servers')).toBeInTheDocument()
  })

  it('narrows by search on name, description and category', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    await userEvent.type(screen.getByLabelText('Search the catalog'), 'pull requests')
    expect(screen.getByText('GitHub')).toBeInTheDocument()
    expect(screen.queryByText('Linear')).toBeNull()
    expect(screen.getByText('1 of 5 servers')).toBeInTheDocument()
  })

  it('says nothing matched, and offers the custom-server door once', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    await userEvent.type(screen.getByLabelText('Search the catalog'), 'zzzz')
    expect(screen.getByText(/No servers match "zzzz"/)).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Add a custom MCP server' })).toHaveLength(1)
  })

  it('always offers the custom-server door in the footer', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    expect(screen.getByRole('link', { name: 'Add a custom MCP server' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/new?from=admin',
    )
  })

  it('shows a connected server with the status its source really has, as a link', async () => {
    mount(fakeClient(), [NOTION_SOURCE])
    await screen.findByText('Notion')
    expect(screen.queryByRole('button', { name: 'Connect Notion' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Notion is needs auth, open it' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/src-notion',
    )
  })

  it('says Connected when the source list has not arrived yet', async () => {
    mount(fakeClient(), [])
    await screen.findByText('Notion')
    expect(screen.getByRole('link', { name: 'Notion is connected, open it' })).toBeInTheDocument()
  })

  it('keeps the search when going into a server and back', async () => {
    mount(fakeClient())
    await screen.findByText('Linear')
    await userEvent.type(screen.getByLabelText('Search the catalog'), 'pull')
    await click('Connect GitHub')
    await click('← All servers')
    expect(screen.getByLabelText('Search the catalog')).toHaveValue('pull')
    expect(screen.queryByText('Linear')).toBeNull()
  })

  it('does not request a logo the server says does not exist', async () => {
    mount(fakeClient())
    await screen.findByText('Slack')
    const images = Array.from(dialog().querySelectorAll('img')).map((img) =>
      img.getAttribute('src'),
    )
    expect(images).toEqual(['/static/icons/mcp/slack.svg'])
  })

  it('says so when the catalog cannot be loaded, and loads it again on request', async () => {
    const catalog = vi.fn().mockRejectedValueOnce(new Error('HTTP 500')).mockResolvedValue([LINEAR])
    mount(fakeClient({ catalog }))
    expect(await screen.findByText(/Failed to load the catalog: HTTP 500/)).toBeInTheDocument()
    await click('Try again')
    expect(await screen.findByText('Linear')).toBeInTheDocument()
  })

  it('says the catalog is empty rather than that nothing matched ""', async () => {
    mount(fakeClient({ catalog: vi.fn(async () => []) }))
    expect(await screen.findByText(/The catalog has no servers/)).toBeInTheDocument()
  })
})

describe('connecting a server that needs no credentials', () => {
  it('registers it, tests the connection, enables it for Everyone and reports the tools found', async () => {
    const client = fakeClient()
    const { onClose, onChanged } = mount(client)
    await openForm('Fetch')
    expect(screen.getByText(/No credentials needed/)).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: /^Fetch docs\s?\(opens in a new tab\)$/ }),
    ).toHaveAttribute('href', 'https://linear.app/docs')
    await click('Connect')

    await screen.findByText('Enable Fetch')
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
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Everyone' })).toBeChecked())
    expect(screen.getByRole('checkbox', { name: 'Engineering' })).not.toBeChecked()
    expect(screen.getByRole('switch', { name: 'Allow write tools' })).not.toBeChecked()

    await click('Enable')
    await screen.findByText('Enabled for Everyone. 2 tools found.')
    expect(client.enable).toHaveBeenCalledWith('new-id', ['g-all'], false)
    expect(
      screen.getByText('Write tools are off. Turn them on from the source page.'),
    ).toBeInTheDocument()
    expect(setupProgress()).toEqual([
      ['Connect', 'complete', false],
      ['Enable', 'complete', false],
      ['Done', 'active', true],
    ])
    expect(screen.getByRole('link', { name: 'Open Fetch' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/new-id',
    )
    expect(onClose).not.toHaveBeenCalled()

    await click('Done')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()
  })

  it('shows which setup step the admin is on, and none while browsing', async () => {
    mount(fakeClient())
    await screen.findByText('Fetch')
    expect(screen.queryByRole('list', { name: 'Setup progress' })).toBeNull()

    await openForm('Fetch')
    expect(setupProgress()[0]).toEqual(['Connect', 'active', true])

    await click('Connect')
    await screen.findByText('Enable Fetch')
    expect(setupProgress()[1]).toEqual(['Enable', 'active', true])
  })

  it('sends the groups picked and the write switch', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Everyone' })).toBeChecked())
    await userEvent.click(screen.getByRole('checkbox', { name: 'Everyone' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Engineering' }))
    await userEvent.click(screen.getByRole('switch', { name: 'Allow write tools' }))
    await click('Enable')
    await screen.findByText('Enabled for Engineering. 2 tools found.')
    expect(client.enable).toHaveBeenCalledWith('new-id', ['g-eng'], true)
    expect(screen.getByText('Write tools are allowed.')).toBeInTheDocument()
  })

  it('does not enable until a group is picked', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Everyone' })).toBeChecked())
    await userEvent.click(screen.getByRole('checkbox', { name: 'Everyone' }))
    await click('Enable')
    expect(await screen.findByText('Pick at least one group, or finish later.')).toBeInTheDocument()
    expect(client.enable).not.toHaveBeenCalled()
  })

  it('points at the Access page when no groups exist yet', async () => {
    mount(fakeClient({ groups: vi.fn(async () => []) }))
    await openForm('Fetch')
    await click('Connect')
    expect(await screen.findByText(/No groups exist yet/)).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: /^Open Access\s?\(opens in a new tab\)$/ }),
    ).toHaveAttribute('href', '/admin/access')
  })

  it('stays on the form with the reason when the connection test fails, and retries from there', async () => {
    const introspect = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('connection refused', 502))
      .mockResolvedValue([READ_TOOL])
    const client = fakeClient({ introspect })
    const { onClose } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    expect(
      await screen.findByText(/The connection test failed: connection refused/),
    ).toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
    expect(client.remove).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '← All servers' })).toBeNull()

    await click('Connect')
    await screen.findByText('Enable Fetch')
    expect(client.create).toHaveBeenCalledTimes(1)
  })

  it('says when the server reported no tools, and keeps it', async () => {
    mount(
      fakeClient({
        enable: vi.fn(async () => ({
          discovery: { attempted: true, listed: 0, registered: 0 },
        })) as never,
      }),
    )
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await click('Enable')
    expect(await screen.findByText(/It didn't report any tools yet/)).toBeInTheDocument()
  })

  it('says when the tool list could not be read, with the reason', async () => {
    mount(
      fakeClient({
        enable: vi.fn(async () => ({
          discovery: { attempted: true, error: 'upstream timed out', listed: 0, registered: 0 },
        })) as never,
      }),
    )
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await click('Enable')
    expect(
      await screen.findByText(/The tool list could not be read: upstream timed out/),
    ).toBeInTheDocument()
  })

  it('stays on the step with the reason when enabling fails', async () => {
    mount(fakeClient({ enable: vi.fn().mockRejectedValue(new ApiError('boom', 500)) as never }))
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await click('Enable')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByText('Enable Fetch')).toBeInTheDocument()
  })
})

describe('connecting a server whose address needs a value from the admin', () => {
  const SNOW = entry({
    slug: 'snowflake',
    name: 'Snowflake',
    category: 'Data',
    description: 'Warehouse.',
    endpoint: 'https://{account}.snowflakecomputing.com/api/v2/mcp',
    auth_type: 'bearer',
    endpoint_params: [
      {
        key: 'account',
        label: 'Account identifier',
        placeholder: 'xy12345',
        help: 'Found in your Snowflake account menu.',
      },
    ],
  })

  it('asks for it before Connect, shows the error at the field, and substitutes it into the endpoint', async () => {
    const client = fakeClient({ catalog: vi.fn(async () => [SNOW]) })
    mount(client)
    await openForm('Snowflake')
    expect(screen.getByText('Found in your Snowflake account menu.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), 'tok')
    await click('Connect')
    expect(await screen.findByText('Enter account identifier.')).toBeInTheDocument()
    expect(client.create).not.toHaveBeenCalled()

    await userEvent.type(screen.getByLabelText('Account identifier'), 'xy12345')
    expect(screen.queryByText('Enter account identifier.')).toBeNull()
    await click('Connect')
    await screen.findByText('Enable Snowflake')
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ url: 'https://xy12345.snowflakecomputing.com/api/v2/mcp' }),
    )
  })

  it('refuses a value that cannot be part of an address', async () => {
    const client = fakeClient({ catalog: vi.fn(async () => [SNOW]) })
    mount(client)
    await openForm('Snowflake')
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), 'tok')
    await userEvent.type(screen.getByLabelText('Account identifier'), 'a/b')
    await click('Connect')
    expect(await screen.findByText(/only letters, digits and hyphens/)).toBeInTheDocument()
    expect(client.create).not.toHaveBeenCalled()
  })
})

describe('connecting a server that needs an API token', () => {
  it('refuses an empty token without creating anything', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await click('Connect')
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a token to continue.')
    expect(client.create).not.toHaveBeenCalled()
  })

  it('puts the cursor in the token field', async () => {
    mount(fakeClient())
    await openForm('GitHub')
    expect(screen.getByLabelText('API token', { exact: true })).toHaveFocus()
  })

  it('stores the token in the vault before testing the connection', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), '  ghp_secret  ')
    await click('Connect')
    await screen.findByText('Enable GitHub')
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'github', scope: 'shared', auth_method: 'bearer' }),
    )
    expect(client.setSecret).toHaveBeenCalledWith('new-id', 'ghp_secret')
    const order = [client.create, client.setSecret, client.introspect].map(
      (fn) => fn.mock.invocationCallOrder[0] ?? 0,
    )
    expect(order).toEqual([...order].sort((a, b) => a - b))
  })

  it('lets the admin correct a wrong token and retry on the same source', async () => {
    const introspect = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('401 Unauthorized', 502))
      .mockResolvedValue([READ_TOOL])
    const client = fakeClient({ introspect })
    mount(client)
    await openForm('GitHub')
    const field = screen.getByLabelText('API token', { exact: true })
    await userEvent.type(field, 'wrong')
    await click('Connect')
    expect(
      await screen.findByText(/Check the token and press Connect to try again/),
    ).toBeInTheDocument()
    await userEvent.clear(field)
    await userEvent.type(field, 'right')
    await click('Connect')
    await screen.findByText('Enable GitHub')
    expect(client.create).toHaveBeenCalledTimes(1)
    expect(client.setSecret).toHaveBeenNthCalledWith(1, 'new-id', 'wrong')
    expect(client.setSecret).toHaveBeenNthCalledWith(2, 'new-id', 'right')
  })

  it('resumes the half-made source instead of creating a second one when saving the token fails', async () => {
    const setSecret = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('vault key not configured', 503))
      .mockResolvedValue(undefined)
    const client = fakeClient({ setSecret })
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), 'tok')
    await click('Connect')
    expect(await screen.findByText('vault key not configured')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove and close' })).toBeInTheDocument()
    await click('Connect')
    await screen.findByText('Enable GitHub')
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
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), 'tok')
    await click('Connect')
    expect(await screen.findByText(/A source named "github" already exists/)).toBeInTheDocument()
    expect(screen.getByText(/Press Connect to add this one as "github_2"/)).toBeInTheDocument()
    await click('Connect')
    await screen.findByText('Enable GitHub')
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
  it('registers the OAuth client, enables it for Everyone and says people connect themselves', async () => {
    const client = fakeClient()
    const { onChanged } = mount(client)
    await openForm('Linear')
    expect(screen.getByText(/registers itself as an app with Linear/)).toBeInTheDocument()
    await click('Set up sign-in')
    await screen.findByText('Enable Linear')
    await click('Enable')
    expect(
      await screen.findByText(
        'Enabled for Everyone. People connect from My connections with their own account; its tools appear when the first person signs in.',
      ),
    ).toBeInTheDocument()
    expect(client.enable).toHaveBeenCalledWith('new-id', ['g-all'], false)
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'linear', scope: 'per_user', auth_method: 'oauth' }),
    )
    expect(client.registerOAuthClient).toHaveBeenCalledWith('new-id')
    expect(client.introspect).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()

    await click('Connect your account')
    expect(assign).toHaveBeenCalledWith('/api/mcp/sources/new-id/oauth/authorize?origin=admin')
  })

  it('asks for a separate AI agent client when Google refuses to register one', async () => {
    const detail = {
      error: 'oauth_discovery_failed',
      manual_client: true,
      agent_client: true,
      message:
        'oauth_discovery_failed: AgentClientRequired: Google MCP servers accept only an agent client',
      authorization_endpoint: 'https://accounts.google.com/o/oauth2/v2/auth',
      token_endpoint: 'https://oauth2.googleapis.com/token',
      issuer: 'https://accounts.google.com',
      redirect_uri: 'https://agnes.example/api/mcp/oauth-client/callback',
    }
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError(JSON.stringify(detail), 502, [], detail)
      }),
    })
    mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText('Linear: enter OAuth client details')
    expect(screen.getByText(/Use this client for an AI-powered agent/)).toBeInTheDocument()
    expect(
      screen.getByText('https://agnes.example/api/mcp/oauth-client/callback'),
    ).toBeInTheDocument()
  })

  it('can be left for later, keeping the registration, and says it is not enabled yet', async () => {
    const client = fakeClient()
    const { notify, onClose } = mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText('Enable Linear')
    await click('Finish later')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(client.enable).not.toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(
      expect.stringContaining('was added for admins only'),
      'warning',
    )
  })

  describe('when the authorization server cannot register clients itself', () => {
    const detail = {
      error: 'oauth_discovery_failed',
      manual_client: true,
      message:
        'oauth_discovery_failed: OAuthDiscoveryError: no registration_endpoint; configure PUT /api/admin/mcp-sources/new-id/oauth/client',
      authorization_endpoint: 'https://as.example/authorize',
      token_endpoint: 'https://as.example/token',
      issuer: 'https://as.example',
      redirect_uri: 'https://agnes.example/api/mcp/oauth/callback',
    }
    const failing = () =>
      fakeClient({
        registerOAuthClient: vi.fn(async () => {
          throw new ApiError(JSON.stringify(detail), 502, [], detail)
        }),
      })

    it('asks for the client details with the redirect URL to give the vendor', async () => {
      const client = failing()
      mount(client)
      await openForm('Linear')
      await click('Set up sign-in')
      await screen.findByText('Linear: enter OAuth client details')

      expect(
        screen.getByRole('button', { name: 'Redirect URL to give the app' }),
      ).toHaveTextContent('https://agnes.example/api/mcp/oauth/callback')
      expect(
        screen.getByRole('link', { name: /^Linear docs\s?\(opens in a new tab\)$/ }),
      ).toBeInTheDocument()
      expect(screen.queryByText(/OAuthDiscoveryError|PUT \//)).toBeNull()
      expect(screen.getByLabelText('Authorization endpoint')).toHaveValue(
        'https://as.example/authorize',
      )
      expect(screen.getByLabelText('Token endpoint')).toHaveValue('https://as.example/token')
      expect(screen.getByLabelText('Issuer (optional)')).toHaveValue('https://as.example')

      await click('Save and continue')
      expect(
        await screen.findByText(
          'Client ID, authorization endpoint and token endpoint are required.',
        ),
      ).toBeInTheDocument()
      expect(client.setOAuthClient).not.toHaveBeenCalled()

      await userEvent.type(screen.getByLabelText('Client ID'), 'abc123')
      await click('Save and continue')
      await screen.findByText('Enable Linear')
      expect(client.setOAuthClient).toHaveBeenCalledWith('new-id', {
        client_id: 'abc123',
        client_secret: '',
        authorization_endpoint: 'https://as.example/authorize',
        token_endpoint: 'https://as.example/token',
        issuer: 'https://as.example',
      })
    })

    it('copies the redirect URL to the clipboard', async () => {
      const writeText = vi.fn(async () => undefined)
      vi.stubGlobal('navigator', { ...window.navigator, clipboard: { writeText } })
      mount(failing())
      await openForm('Linear')
      await click('Set up sign-in')
      await screen.findByText('Linear: enter OAuth client details')
      await click('Redirect URL to give the app')
      expect(writeText).toHaveBeenCalledWith('https://agnes.example/api/mcp/oauth/callback')
    })

    it('asks before throwing away what was typed when the panel is dismissed', async () => {
      const client = failing()
      const { onClose } = mount(client)
      await openForm('Linear')
      await click('Set up sign-in')
      await screen.findByText('Linear: enter OAuth client details')
      await userEvent.type(screen.getByLabelText('Client ID'), 'abc123')

      await userEvent.keyboard('{Escape}')
      expect(
        await screen.findByText(/closing now deletes it and anything you typed/),
      ).toBeInTheDocument()
      expect(client.remove).not.toHaveBeenCalled()
      expect(onClose).not.toHaveBeenCalled()

      await click('Keep editing')
      expect(screen.getByLabelText('Client ID')).toHaveValue('abc123')
      expect(screen.queryByText(/closing now deletes it/)).toBeNull()
    })

    it('removes the half-made source once the admin confirms', async () => {
      const client = failing()
      const { notify, onClose } = mount(client)
      await openForm('Linear')
      await click('Set up sign-in')
      await screen.findByText('Linear: enter OAuth client details')
      await userEvent.keyboard('{Escape}')
      await click('Remove and close')
      await waitFor(() => expect(client.remove).toHaveBeenCalledWith('new-id'))
      expect(onClose).toHaveBeenCalled()
      expect(notify).toHaveBeenCalledWith(
        'Linear setup was cancelled and the incomplete source removed.',
        'success',
      )
    })
  })

  it('shows the reason, not the raw JSON, for a discovery failure it cannot work around', async () => {
    const detail = {
      error: 'oauth_discovery_failed',
      message:
        'oauth_discovery_failed: OAuthDiscoveryError: authorization server does not advertise PKCE S256 support',
    }
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError(JSON.stringify(detail), 502, [], detail)
      }),
    })
    mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('authorization server does not advertise PKCE S256 support')
    expect(alert.textContent).not.toContain('{')
    expect(alert.textContent).not.toContain('OAuthDiscoveryError')
  })

  it('offers retry or removal, and a way to fix the public URL, when the OAuth client cannot be created', async () => {
    const detail = {
      error: 'public_url_not_configured',
      message:
        'no public URL is configured for this server. Set one at /admin/server-config, then retry.',
    }
    const client = fakeClient({
      registerOAuthClient: vi
        .fn()
        .mockRejectedValueOnce(new ApiError(JSON.stringify(detail), 409, [], detail))
        .mockResolvedValue({
          source_id: 'new-id',
          has_client_secret: true,
          google_sign_in_client: false,
        }),
    })
    const { onClose } = mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    const alert = await screen.findByText(/OAuth client could not be created/)
    expect(alert.textContent).not.toContain('..')
    expect(alert.textContent).toContain('Remove and close to delete the incomplete source')
    expect(
      screen.getByRole('link', { name: /^Open Instance settings\s?\(opens in a new tab\)$/ }),
    ).toHaveAttribute('href', '/admin/server-config')
    expect(screen.queryByRole('button', { name: '← All servers' })).toBeNull()

    await click('Set up sign-in')
    await screen.findByText('Enable Linear')
    expect(client.create).toHaveBeenCalledTimes(1)
    expect(onClose).not.toHaveBeenCalled()
    expect(
      screen.queryByRole('link', { name: /^Open Instance settings\s?\(opens in a new tab\)$/ }),
    ).toBeNull()
  })

  it('removes the unusable source when the failure is closed', async () => {
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError('public_url_unset', 409)
      }),
    })
    const { onClose } = mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText(/OAuth client could not be created/)
    await click('Remove and close')
    await waitFor(() => expect(client.remove).toHaveBeenCalledWith('new-id'))
    expect(onClose).toHaveBeenCalled()
  })
})

describe('closing the panel', () => {
  it('says it is not enabled yet when it is closed at the enable step', async () => {
    const client = fakeClient()
    const { notify, onClose, onChanged } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Enable Fetch')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(
      "Fetch was added but isn't enabled for anyone yet. Open it from the list to enable it.",
      'warning',
    )
  })

  it('does not touch the list when nothing was created', async () => {
    const client = fakeClient()
    const { onClose, onChanged, notify } = mount(client)
    await screen.findByText('Linear')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onChanged).not.toHaveBeenCalled()
    expect(notify).not.toHaveBeenCalled()
    expect(client.remove).not.toHaveBeenCalled()
  })

  it('ignores every way of closing while a request is in flight, and cannot be cancelled', async () => {
    const gate = hold<string>()
    const client = fakeClient({ create: vi.fn(() => gate.promise) })
    const { onClose } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByRole('button', { name: 'Connecting…' })
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()

    await userEvent.keyboard('{Escape}')
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Connect Fetch' })).toBeInTheDocument()

    gate.release('new-id')
    await screen.findByText('Enable Fetch')
  })

  it('removes a source that finishes being created after the panel was closed from the address bar', async () => {
    const gate = hold<string>()
    const client = fakeClient({ create: vi.fn(() => gate.promise) })
    const { setOpen } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByRole('button', { name: 'Connecting…' })

    setOpen(false)
    gate.release('late-id')
    await waitFor(() => expect(client.remove).toHaveBeenCalledWith('late-id'))
    expect(client.introspect).not.toHaveBeenCalled()
  })

  it('keeps a half-made source when the panel is closed from the address bar, and says it is unfinished', async () => {
    const detail = {
      manual_client: true,
      message: 'oauth_discovery_failed: no registration_endpoint',
    }
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => {
        throw new ApiError(JSON.stringify(detail), 502, [], detail)
      }),
    })
    const { notify, onChanged, setOpen } = mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText('Linear: enter OAuth client details')

    setOpen(false)
    await waitFor(() =>
      expect(notify).toHaveBeenCalledWith(
        expect.stringContaining("Linear was added but can't connect yet"),
        'warning',
      ),
    )
    expect(client.remove).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()
    setOpen(true)
    expect(await screen.findByRole('button', { name: 'Connect Linear' })).toBeInTheDocument()
  })
})

function setupProgress() {
  return within(screen.getByRole('list', { name: 'Setup progress' }))
    .getAllByRole('listitem')
    .map((item) => {
      const step = item.matches('[data-status]') ? item : item.querySelector('[data-status]')
      return [
        ['Connect', 'Enable', 'Done'].find((label) => item.textContent?.includes(label)),
        step?.getAttribute('data-status'),
        item.matches('[aria-current="step"]') ||
          item.querySelector('[aria-current="step"]') !== null,
      ]
    })
}
