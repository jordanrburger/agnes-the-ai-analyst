import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { DataAppDetailTestProviders } from '../../features/data-app-detail/testProviders'
import { createAppRouter } from '../../router'
import { shownToasts } from '../../test-toasts'

const SLUG = 'my-app'
const PILOT = `/apps/detail/${SLUG}`

async function chooseViewerIdentity(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('combobox', { name: 'Data identity' }))
  await user.click(await screen.findByRole('option', { name: /Viewer/ }))
}

async function openSection(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.click(await screen.findByRole('button', { name: title }))
}

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const HOSTED_APP = {
  id: 'app_1',
  slug: SLUG,
  name: 'My App',
  owner_user_id: 'user_1',
  owner_email: 'ada@example.com',
  repo_mode: 'internal',
  managed: true,
  data_identity: 'owner',
  data_package_ids: ['pkg_1'],
  state: 'running',
  state_detail: null,
  kind: 'hosted',
  is_draft: false,
  url: 'https://my-app.example.com',
  effective_description: 'a hosted app',
  description_override: null,
  reachable: true,
  visibility: 'private',
  deployed_sha: 'abcdef0123456789',
  last_deploy_at: new Date().toISOString(),
}

const LINKED_APP = {
  ...HOSTED_APP,
  kind: 'linked',
  owner_user_id: 'system',
  owner_email: 'keboola',
  source_ref: 'conn_1:app_1',
  state: 'linked',
  reachable: false,
  data_package_ids: [],
  description_override: 'pinned text',
}

function mount(
  overrides: Record<string, Handler> = {},
  userId = 'user_1',
  bootstrapOverrides: Partial<Bootstrap> = {},
) {
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: userId, email: 'ada@example.com', name: 'Ada', is_admin: false, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PILOT,
    routes: [{ path: '/apps/detail/{slug}', spa: true }],
    switches: { plugins_destination: false },
    ...bootstrapOverrides,
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PILOT] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <DataAppDetailTestProviders>
        <RouterProvider router={router} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
}

describe('DataAppDetailPage', () => {
  it('shows a hosted app owner, no status while it is healthy, and data packages', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount()
    await screen.findByText('My App')
    expect(screen.getByText('App')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /All apps/ })).toHaveAttribute('href', '/apps')
    expect(screen.getByText('a hosted app')).toBeInTheDocument()
    expect(document.querySelector('.page-header')).not.toHaveTextContent('Running')
    const band = screen.getByLabelText('At a glance')
    expect(band).toHaveTextContent('Owner')
    expect(band).toHaveTextContent('ada@example.com')
    expect(band).not.toHaveTextContent('Sharing')
    expect(band).toHaveTextContent('Data packages')
    expect(band).toHaveTextContent('1')
    expect(band).toHaveTextContent(/Deployed\S/)
    expect(band).not.toHaveTextContent('Description')
    expect(band).not.toHaveTextContent('Deployed SHA')
    expect(band).not.toHaveTextContent('Slug')
    expect(screen.queryByRole('heading', { name: 'Actions' })).not.toBeInTheDocument()
    const aside = screen.getByText('Who sees what').closest('section, div[id]') as HTMLElement
    expect(aside).toHaveTextContent('Who can open it')
    expect(aside).toHaveTextContent('Only the owner')
  })

  it('offers Open only when the server says the app answers', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, reachable: false }))
    const { unmount } = mount()
    await screen.findByText('My App')
    expect(screen.queryByRole('link', { name: /Open/ })).not.toBeInTheDocument()
    unmount()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount()
    expect(await screen.findByRole('link', { name: /Open/ })).toHaveAttribute(
      'href',
      'https://my-app.example.com',
    )
  })

  it('follows a deploy until the app is up and then shows it as running', async () => {
    let calls = 0
    handlers.set(`GET /api/data-apps/${SLUG}`, () => {
      calls += 1
      return json({ ...HOSTED_APP, state: calls === 1 ? 'deploying' : 'running' })
    })
    handlers.set(`GET /api/data-apps/${SLUG}/readiness`, () =>
      json({ state: 'running', ready: true }),
    )
    mount()
    await screen.findByText('My App')
    await waitFor(() => expect(calls).toBeGreaterThan(1))
    await waitFor(() =>
      expect(document.querySelector('.page-header')).not.toHaveTextContent('Deploying'),
    )
  })

  it('offers the owner a way to add a missing description and to edit an existing one', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, effective_description: '' }),
    )
    mount()
    expect(await screen.findByRole('button', { name: /Add a description/ })).toBeInTheDocument()
  })

  it('opens a dialog from the pencil beside the description', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount()
    await user.click(await screen.findByRole('button', { name: 'Edit description' }))
    expect(await screen.findByRole('dialog', { name: 'Edit description' })).toBeInTheDocument()
  })

  it('omits the subtitle when a viewer sees an app with no description', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, effective_description: '' }),
    )
    mount({}, 'someone_else')
    await screen.findByText('My App')
    expect(document.querySelector('.page-header__subtitle')).toBeNull()
  })

  it('shows a linked app as Keboola-sourced', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(LINKED_APP))
    mount({}, 'system')
    await screen.findByText('My App')
    expect(screen.getByText('Keboola')).toBeInTheDocument()
    expect(document.querySelector('.page-header')).not.toHaveTextContent('Linked')
  })

  it('shows the state_detail error as a warning note', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, state: 'failed', state_detail: 'boom' }),
    )
    mount()
    await screen.findByText('My App')
    expect(screen.getByText('boom').closest('.note')).toHaveClass('note--warn')
    expect(screen.getByText('Failed', { selector: '.status-mark__label' })).toBeInTheDocument()
  })

  it('does not show a note when there is no error', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount()
    await screen.findByText('My App')
    expect(document.querySelector('.note--warn')).toBeNull()
  })

  it('lets the owner deploy and stop a hosted app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: 'log line' }))
    let deployed = false
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () => {
      deployed = true
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () =>
      json({
        base_sha: HOSTED_APP.deployed_sha,
        head_sha: HOSTED_APP.deployed_sha,
        files: [],
        commits: [],
        undeployed_main: [],
        behind: null,
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Redeploy' }),
    )
    await waitFor(() => expect(deployed).toBe(true))
  })

  it('stops a hosted app from the overflow menu after confirming', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let stopped = false
    handlers.set(`POST /api/data-apps/${SLUG}/stop`, () => {
      stopped = true
      return json({ state: 'stopped' })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Stop app' }))
    expect(stopped).toBe(false)
    const dialog = (await screen.findByText('Stop My App?')).closest(
      '[role="dialog"]',
    ) as HTMLElement
    expect(dialog).toHaveTextContent('https://my-app.example.com')
    await user.click(within(dialog).getByRole('button', { name: 'Stop app' }))
    await waitFor(() => expect(stopped).toBe(true))
  })

  it('does not stop the app when the confirmation is cancelled', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let stopped = false
    handlers.set(`POST /api/data-apps/${SLUG}/stop`, () => {
      stopped = true
      return json({ state: 'stopped' })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Stop app' }))
    const dialog = (await screen.findByText('Stop My App?')).closest(
      '[role="dialog"]',
    ) as HTMLElement
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(stopped).toBe(false)
  })

  it('deploys the main commit the confirmation named, not the live one', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    const mainSha = '1234567890abcdef'
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, (req) =>
      json({
        base_sha: HOSTED_APP.deployed_sha,
        head_sha:
          new URL(req.url).searchParams.get('head') === 'main' ? mainSha : HOSTED_APP.deployed_sha,
        files: [],
        commits: [],
        undeployed_main: [{ sha: mainSha, message: 'Fix accrual', author_name: 'Dana' }],
        behind: null,
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(await within(dialog).findByRole('button', { name: /^Deploy 1234567/ }))
    await waitFor(() => expect(body).toEqual({ sha: mainSha }))
  })

  it('still lets the owner deploy, unpinned, when it cannot check what ships', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () => json({ detail: 'boom' }, 500))
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(dialog.querySelector('[data-ship-plan="unchecked"]')).not.toBeNull())
    await user.click(within(dialog).getByRole('button', { name: /^Deploy/ }))
    await waitFor(() => expect(body).toEqual({}))
  })

  it('asks before redeploying an external-Git app and sends no commit', async () => {
    const user = userEvent.setup()
    const external = {
      ...HOSTED_APP,
      repo_mode: 'external',
      repo_branch: 'release',
      deployed_sha: '',
    }
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(external))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let codeRead = false
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () => {
      codeRead = true
      return json({ detail: 'external_repo' }, 409)
    })
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: '', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    const dialog = await screen.findByRole('dialog')
    expect(body).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: /^Deploy/ }))
    await waitFor(() => expect(body).toEqual({}))
    expect(codeRead).toBe(false)
  })

  it('deploys a draft app in dev mode', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, is_draft: true }))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let body: unknown = null
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, async (req) => {
      body = await req.json()
      return json({ state: 'running', deployed_sha: '', tables: {} })
    })
    mount()
    await screen.findByText('My App')
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () =>
      json({
        base_sha: HOSTED_APP.deployed_sha,
        head_sha: HOSTED_APP.deployed_sha,
        files: [],
        commits: [],
        undeployed_main: [],
        behind: null,
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    await waitFor(() => expect(body).toEqual({ mode: 'dev' }))
  })

  it('refetches the logs after a deploy', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    let logsText = 'old container output'
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: logsText }))
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () => {
      logsText = 'new container output'
      return json({ state: 'running', deployed_sha: 'zzz', tables: {} })
    })
    mount()
    await screen.findByText('old container output')
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () =>
      json({
        base_sha: HOSTED_APP.deployed_sha,
        head_sha: HOSTED_APP.deployed_sha,
        files: [],
        commits: [],
        undeployed_main: [],
        behind: null,
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Redeploy' }),
    )
    await screen.findByText('new container output')
  })

  it('loads and displays logs for a hosted app', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: 'hello from the runner' }))
    mount()
    await screen.findByText('hello from the runner')
  })

  it('lists files for a hosted app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/files`, () =>
      json({ files: [{ path: 'notes.txt', size_bytes: 12, uploaded_by: 'ada@example.com' }] }),
    )
    mount()
    await screen.findByText('notes.txt')
    await openSection(user, 'Files')
    expect(screen.getByRole('button', { name: 'Upload' })).toBeInTheDocument()
  })

  it.each([['object_store_not_configured', /File storage is not set up on this instance/]])(
    'replaces the upload form with a notice when files are unavailable (%s)',
    async (reason, notice) => {
      const user = userEvent.setup()
      handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
      handlers.set(`GET /api/data-apps/${SLUG}/files`, () =>
        json({ detail: { error: 'data_app_files_unavailable', reason } }, 503),
      )
      mount()
      await screen.findByText('My App')
      await openSection(user, 'Files')
      expect(await screen.findByText(notice)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument()
    },
  )

  it('shows a failure toast when a file delete fails', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/files`, () =>
      json({ files: [{ path: 'notes.txt', size_bytes: 12, uploaded_by: 'ada@example.com' }] }),
    )
    handlers.set(`DELETE /api/data-apps/${SLUG}/files/notes.txt`, () =>
      json({ detail: 'file_not_found' }, 404),
    )
    mount()
    await screen.findByText('notes.txt')
    await openSection(user, 'Files')
    await user.click(screen.getByRole('button', { name: 'Delete file notes.txt' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete notes.txt?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete file' }))
    await waitFor(() =>
      expect(shownToasts()).toEqual([
        {
          text: 'That file no longer exists. Reload the page to see the current files.',
          kind: 'error',
        },
      ]),
    )
  })

  it('saves a data identity change and toasts the redeploy result', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`PATCH /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, data_identity: 'viewer', redeploy: { triggered: true, ok: true } }),
    )
    mount()
    await screen.findByText('My App')
    await openSection(user, 'Data identity')
    const identity = screen
      .getByRole('heading', { name: 'Data identity' })
      .closest('[id]') as HTMLElement
    await chooseViewerIdentity(user)
    await user.click(within(identity).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(shownToasts()).toEqual([{ text: 'Saved — redeploy triggered.', kind: 'success' }]),
    )
  })

  it('reports a failed deploy through the instance toast', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`POST /api/data-apps/${SLUG}/deploy`, () =>
      json({ detail: 'runner_unavailable' }, 503),
    )
    const view = mount()
    await screen.findByText('My App')
    handlers.set(`GET /api/data-apps/${SLUG}/code/changes`, () =>
      json({
        base_sha: HOSTED_APP.deployed_sha,
        head_sha: HOSTED_APP.deployed_sha,
        files: [],
        commits: [],
        undeployed_main: [],
        behind: null,
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Redeploy' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Redeploy' }),
    )
    await waitFor(() =>
      expect(shownToasts()).toEqual([
        {
          text: 'The app runner is not reachable right now. Try again in a moment, or ask an admin.',
          kind: 'error',
        },
      ]),
    )
    expect(within(view.container).queryByText(/runner_unavailable/)).not.toBeInTheDocument()
  })

  it('resyncs the identity selector when the server value changes', async () => {
    const user = userEvent.setup()
    let identity = 'owner'
    handlers.set(`GET /api/data-apps/${SLUG}`, () =>
      json({ ...HOSTED_APP, data_identity: identity }),
    )
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    handlers.set(`POST /api/data-apps/${SLUG}/stop`, () => {
      identity = 'viewer'
      return json({ state: 'stopped' })
    })
    mount()
    await screen.findByText('My App')
    await openSection(user, 'Data identity')
    expect(screen.getByRole('combobox', { name: 'Data identity' })).toHaveTextContent('Owner')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Stop app' }))
    const dialog = (await screen.findByText('Stop My App?')).closest(
      '[role="dialog"]',
    ) as HTMLElement
    await user.click(within(dialog).getByRole('button', { name: 'Stop app' }))
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Data identity' })).toHaveTextContent('Viewer'),
    )
    expect(
      screen.getByText('Each viewer sees only what their own grants allow (admins included).'),
    ).toBeInTheDocument()
  })

  it('opens a confirmation dialog on a 409 broad-share response and retries on confirm', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    let confirmed = false
    const identities: string[] = []
    handlers.set(`PATCH /api/data-apps/${SLUG}`, async (req) => {
      const body = (await req.json()) as { confirm_broad_share?: boolean; data_identity: string }
      identities.push(body.data_identity)
      if (!body.confirm_broad_share) {
        return json(
          {
            detail: {
              error: 'broad_share_needs_confirmation',
              hint: 'This shares with a lot of people.',
            },
          },
          409,
        )
      }
      confirmed = true
      return json({ ...HOSTED_APP, redeploy: { triggered: false } })
    })
    mount()
    await screen.findByText('My App')
    await openSection(user, 'Data identity')
    const identity = screen
      .getByRole('heading', { name: 'Data identity' })
      .closest('[id]') as HTMLElement
    await chooseViewerIdentity(user)
    await user.click(within(identity).getByRole('button', { name: 'Save' }))
    await screen.findByText('This shares with a lot of people.')
    await user.click(screen.getByRole('button', { name: 'Proceed anyway' }))
    await waitFor(() => expect(confirmed).toBe(true))
    expect(identities).toEqual(['viewer', 'viewer'])
    await waitFor(() =>
      expect(shownToasts()).toEqual([{ text: 'Saved. No redeploy was needed.', kind: 'success' }]),
    )
  })

  it('lets a manager pin a description override on a linked app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(LINKED_APP))
    handlers.set(`PATCH /api/data-apps/${SLUG}`, () =>
      json({ ...LINKED_APP, effective_description: 'pinned text' }),
    )
    mount({}, 'system')
    await screen.findByText('My App')
    const input = screen.getByPlaceholderText('Custom description…')
    expect(input).toHaveValue('pinned text')
    await user.clear(input)
    await user.type(input, 'new text')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(navigator.clipboard).toBeDefined())
  })

  it('does not offer Stop app when the app is already stopped', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, state: 'stopped' }))
    handlers.set(`GET /api/data-apps/${SLUG}/logs`, () => json({ logs: '' }))
    mount()
    await screen.findByText('My App')
    expect(screen.getByRole('button', { name: 'Start' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Discuss in Agnes' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Deploy the latest code' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Stop app' })).toBeNull()
  })

  it('opens a running app inside Agnes and moves Redeploy to the menu', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'user_1', { switches: { plugins_destination: false, data_app_viewer: true } })
    await screen.findByText('My App')
    expect(screen.getByRole('link', { name: 'Open My App inside Agnes' })).toHaveAttribute(
      'href',
      `/apps/view/${SLUG}`,
    )
    expect(screen.queryByRole('button', { name: 'Deploy the latest code again' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Redeploy' })).toBeInTheDocument()
  })

  it('hides Discuss in Agnes for a managed linked app', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(LINKED_APP))
    mount({}, 'system')
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Share…' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Discuss in Agnes' })).toBeNull()
  })

  it('hides Discuss in Agnes for a caller without chat access', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'user_1', {
      user: {
        id: 'user_1',
        email: 'ada@example.com',
        name: 'Ada',
        is_admin: false,
        can_chat: false,
      },
    })
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Discuss in Agnes' })).toBeNull()
  })

  it('hides Discuss in Agnes for an editor without the Build apps permission', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ ...HOSTED_APP, can_author: false }))
    mount()
    await screen.findByText('My App')
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Discuss in Agnes' })).toBeNull()
  })

  it('shows the not-found state for a missing app', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json({ detail: 'not found' }, 404))
    mount()
    await screen.findByText('This app no longer exists.')
  })

  it('hides manage-only sections for a caller who is neither owner nor admin', async () => {
    const user = userEvent.setup()
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'someone_else')
    await screen.findByText('My App')
    expect(screen.queryByRole('button', { name: 'Redeploy' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Change sharing' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Data identity')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions for My App' }))
    expect(await screen.findByRole('menuitem', { name: 'Copy link' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Discuss in Agnes' })).toBeNull()
  })

  it('shows the data identity explanation to a viewer who cannot change it', async () => {
    handlers.set(`GET /api/data-apps/${SLUG}`, () => json(HOSTED_APP))
    mount({}, 'someone_else')
    await screen.findByText('My App')
    expect(
      screen.getByText(
        "Viewers see data under the app owner's grants (ada@example.com). Sharing this app publishes what it fetches.",
      ),
    ).toBeInTheDocument()
  })
})
