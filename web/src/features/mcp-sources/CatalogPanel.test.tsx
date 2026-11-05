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
  { id: 'g-all', name: 'Everyone' },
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
    registerTool: vi.fn(async () => undefined),
    adoptExistingTool: vi.fn(async () => undefined),
    groups: vi.fn(async () => GROUPS),
    grant: vi.fn(async () => ({ granted: 1, alreadyGranted: 0, total: 1, adminOnly: 1 })),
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
  it('registers it, lets the admin pick tools, then groups, then confirms what happened', async () => {
    const client = fakeClient()
    const { onClose, onChanged } = mount(client)
    await openForm('Fetch')
    expect(screen.getByText(/No credentials needed/)).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: /^Fetch docs\s?\(opens in a new tab\)$/ }),
    ).toHaveAttribute('href', 'https://linear.app/docs')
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
    await screen.findByText('Fetch: who can use it?')
    expect(client.registerTool).toHaveBeenCalledTimes(1)
    expect(client.registerTool).toHaveBeenCalledWith('new-id', READ_TOOL)

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Engineering' }))
    await click('Grant access')
    await screen.findByText(/1 tool registered and shared with 1 group/)
    expect(client.grant).toHaveBeenCalledWith('new-id', 'g-eng')
    expect(setupProgress()).toEqual([
      ['Connect', 'complete', false],
      ['Choose tools', 'complete', false],
      ['Who can use it', 'complete', false],
      ['Done', 'active', true],
    ])
    expect(
      screen.getByText(
        "1 write tool stays admin-only until you allow it one by one from the source's page.",
      ),
    ).toBeInTheDocument()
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
    const current = () =>
      within(screen.getByRole('list', { name: 'Setup progress' }))
        .getAllByRole('listitem')
        .find(
          (item) =>
            item.querySelector('[aria-current="step"]') || item.matches('[aria-current="step"]'),
        )
    expect(current()).toHaveTextContent('Connect')

    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    expect(current()).toHaveTextContent('Choose tools')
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

  it('filters a long tool list', async () => {
    const many = Array.from({ length: 14 }, (_, i) => ({
      ...READ_TOOL,
      name: `tool_${i}`,
      description: i === 3 ? 'finds invoices' : 'does a thing',
    }))
    mount(fakeClient({ introspect: vi.fn(async () => many) }))
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await userEvent.type(screen.getByLabelText('Filter tools'), 'invoices')
    expect(screen.getByRole('checkbox', { name: /tool_3/ })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /tool_4/ })).toBeNull()
  })

  it('shows no tool filter for a short list', async () => {
    mount(fakeClient())
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    expect(screen.queryByLabelText('Filter tools')).toBeNull()
  })

  it('keeps the source but registers nothing when every tool is left off, and says so', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('None')
    await click('Continue')
    expect(await screen.findByText(/No tools are turned on yet/)).toBeInTheDocument()
    expect(client.registerTool).not.toHaveBeenCalled()
    expect(client.groups).not.toHaveBeenCalled()
  })

  it('does not grant until a group is picked, and lets the admin skip with a clear result', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    await screen.findByRole('checkbox', { name: 'Everyone' })
    await click('Grant access')
    expect(await screen.findByText('Pick at least one group, or skip for now.')).toBeInTheDocument()
    expect(client.grant).not.toHaveBeenCalled()
    await click('Skip for now')
    expect(await screen.findByText(/no group can use Fetch yet/)).toBeInTheDocument()
    expect(setupProgress()).toEqual([
      ['Connect', 'complete', false],
      ['Choose tools', 'complete', false],
      ['Who can use it', 'upcoming', false],
      ['Done', 'active', true],
    ])
  })

  it('points at the Access page when no groups exist yet', async () => {
    mount(fakeClient({ groups: vi.fn(async () => []) }))
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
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
    await screen.findByText('Fetch: choose tools')
    expect(client.create).toHaveBeenCalledTimes(1)
  })

  it('says a connected server reported no tools, and keeps it', async () => {
    mount(fakeClient({ introspect: vi.fn(async () => []) }))
    await openForm('Fetch')
    await click('Connect')
    expect(await screen.findByText(/It didn't report any tools/)).toBeInTheDocument()
    expect(setupProgress()).toEqual([
      ['Connect', 'complete', false],
      ['Choose tools', 'upcoming', false],
      ['Who can use it', 'upcoming', false],
      ['Done', 'active', true],
    ])
  })

  it('reports a registration failure with how many tools made it, and resumes', async () => {
    const registerTool = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new ApiError('database is locked', 500))
      .mockResolvedValue(undefined)
    const client = fakeClient({
      introspect: vi.fn(async () => [
        READ_TOOL,
        { ...READ_TOOL, name: 'two' },
        { ...READ_TOOL, name: 'three' },
      ]),
      registerTool,
    })
    mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    expect(
      await screen.findByText(/Registered 1 of 3 tools, then it failed: database is locked/),
    ).toBeInTheDocument()
    await click('Continue')
    await screen.findByText('Fetch: who can use it?')
    expect(registerTool).toHaveBeenCalledTimes(5)
  })

  it('adopts a tool that is already registered, and reports a reserved name', async () => {
    const registerTool = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('tool_id_exists', 409, [], 'tool_id_exists'))
      .mockRejectedValueOnce(new ApiError('tool_name_reserved', 409, [], 'tool_name_reserved'))
      .mockResolvedValue(undefined)
    const adoptExistingTool = vi.fn(async () => undefined)
    const client = fakeClient({
      adoptExistingTool,
      introspect: vi.fn(async () => [
        READ_TOOL,
        { ...READ_TOOL, name: 'query' },
        { ...READ_TOOL, name: 'three' },
      ]),
      registerTool,
    })
    mount(client, [], 'Acme')
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    await screen.findByText('Fetch: who can use it?')
    expect(screen.getByText(/2 tools registered/)).toBeInTheDocument()
    expect(adoptExistingTool).toHaveBeenCalledWith('new-id', READ_TOOL)
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Everyone' }))
    await click('Grant access')
    expect(
      await screen.findByText(/query was not registered because Acme reserves/),
    ).toBeInTheDocument()
  })

  it('stops when an already registered tool belongs to another source', async () => {
    const registerTool = vi
      .fn()
      .mockRejectedValue(new ApiError('tool_id_exists', 409, [], 'tool_id_exists'))
    const adoptExistingTool = vi.fn(async () => {
      throw new Error('list_issues is already registered on another source')
    })
    mount(
      fakeClient({ introspect: vi.fn(async () => [READ_TOOL]), registerTool, adoptExistingTool }),
    )
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    expect(
      await screen.findByText(
        /Registered 0 of 1 tools, then it failed: list_issues is already registered on another source/,
      ),
    ).toBeInTheDocument()
  })

  it('refuses to go on when every selected tool has a reserved name', async () => {
    const registerTool = vi
      .fn()
      .mockRejectedValue(new ApiError('tool_name_reserved', 409, [], 'tool_name_reserved'))
    mount(fakeClient({ introspect: vi.fn(async () => [READ_TOOL]), registerTool }))
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    expect(
      await screen.findByText(/None of the selected tools could be registered: list_issues/),
    ).toBeInTheDocument()
    expect(screen.getByText('Fetch: choose tools')).toBeInTheDocument()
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

  it('stores the token in the vault before reading the tool list', async () => {
    const client = fakeClient()
    mount(client)
    await openForm('GitHub')
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), '  ghp_secret  ')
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
    await screen.findByText('GitHub: choose tools')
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
    await userEvent.type(screen.getByLabelText('API token', { exact: true }), 'tok')
    await click('Connect')
    expect(await screen.findByText(/A source named "github" already exists/)).toBeInTheDocument()
    expect(screen.getByText(/Press Connect to add this one as "github_2"/)).toBeInTheDocument()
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
    expect(screen.getByText(/registers itself as an app with Linear/)).toBeInTheDocument()
    await click('Set up sign-in')
    await screen.findByText('Linear is set up')
    expect(
      screen.getByText(/Nobody has signed in yet, so no tools are available/),
    ).toBeInTheDocument()
    expect(client.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'linear', scope: 'per_user', auth_method: 'oauth' }),
    )
    expect(client.registerOAuthClient).toHaveBeenCalledWith('new-id')
    expect(client.introspect).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()

    await click('Connect your account')
    expect(assign).toHaveBeenCalledWith('/api/mcp/sources/new-id/oauth/authorize?origin=admin')
  })

  it("shows the redirect URL to add when people sign in with the instance's Google app", async () => {
    const client = fakeClient({
      registerOAuthClient: vi.fn(async () => ({
        source_id: 'new-id',
        has_client_secret: true,
        google_sign_in_client: true,
        redirect_uri: 'https://agnes.example/api/mcp/oauth-client/callback',
      })),
    })
    mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText('Linear is set up')
    expect(
      screen.getByText('https://agnes.example/api/mcp/oauth-client/callback'),
    ).toBeInTheDocument()
  })

  it('can be left for later, keeping the registration', async () => {
    const client = fakeClient()
    const { notify, onClose } = mount(client)
    await openForm('Linear')
    await click('Set up sign-in')
    await screen.findByText('Linear is set up')
    await click('Done for now')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(expect.stringContaining('Linear is set up'), 'success')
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
      await screen.findByText('Linear is set up')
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
    await screen.findByText('Linear is set up')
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
  it('says what is left to finish when it is closed at the tool step', async () => {
    const client = fakeClient()
    const { notify, onClose, onChanged } = mount(client)
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(client.remove).not.toHaveBeenCalled()
    expect(onChanged).toHaveBeenCalled()
    expect(notify).toHaveBeenCalledWith(
      'Fetch was added with no tools turned on. Open it from the list to choose tools.',
      'warning',
    )
  })

  it('says the same when "Finish later" is used', async () => {
    const { notify, onClose } = mount(fakeClient())
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Finish later')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(notify).toHaveBeenCalledWith(expect.stringContaining('no tools turned on'), 'warning')
  })

  it('says nobody can use it yet when it is closed at the group step', async () => {
    const { notify, onClose } = mount(fakeClient())
    await openForm('Fetch')
    await click('Connect')
    await screen.findByText('Fetch: choose tools')
    await click('Continue')
    await screen.findByText('Fetch: who can use it?')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(notify).toHaveBeenCalledWith(
      expect.stringContaining('no group can use it yet'),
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
    await screen.findByText('Fetch: choose tools')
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
        ['Connect', 'Choose tools', 'Who can use it', 'Done'].find((label) =>
          item.textContent?.includes(label),
        ),
        step?.getAttribute('data-status'),
        item.matches('[aria-current="step"]') ||
          item.querySelector('[aria-current="step"]') !== null,
      ]
    })
}
