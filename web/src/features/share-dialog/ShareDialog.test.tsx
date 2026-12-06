import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ShareDialog } from './ShareDialog'
import { AccessSection } from '../artifact-detail/AccessSection'
import { artifactDetailApi } from '../artifact-detail/api'

const copies = vi.hoisted(() => ({
  copyText: vi.fn(async () => true),
  copyTitledLink: vi.fn(async () => true),
}))
vi.mock('../../patterns/useCopy', async (original) => ({
  ...(await original<typeof import('../../patterns/useCopy')>()),
  ...copies,
}))

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: vi.fn(),
}))

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
]

let calls: { method: string; path: string; body: unknown }[]
let settingsCalls: unknown[]
let settingsResponse: () => Response
let readyResponse: () => Response
let sharedWith: string[]
let declined: unknown[]
let seenResponse: () => Response
let shareResponse: () => Response
let groupsResponse: () => Response
let anaLevel: string
let generation: number
let outcomeResponse: (body: unknown) => Response
let savedUsers: unknown[]

beforeEach(() => {
  calls = []
  settingsCalls = []
  settingsResponse = () => json({ id: 'a3' })
  readyResponse = () => json({ id: 'a3', status: 'ready' })
  sharedWith = []
  declined = []
  seenResponse = () => json({ acknowledged: 1 })
  shareResponse = () => json({ resource_type: 'agent', resource_id: 'a3', group_ids: ['g_fin'] })
  groupsResponse = () => json(GROUPS)
  anaLevel = 'contribute'
  generation = 1
  savedUsers = [{ user_id: 'u1', email: 'ann@example.test', name: 'Ann', level: 'read' }]
  outcomeResponse = () => json({ detail: 'not stubbed' }, 404)
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'GET' && pathname === '/api/sharing/groups') return groupsResponse()
    if (req.method === 'GET' && pathname === '/api/sharing/artifact/a3')
      return json({
        resource_type: 'artifact',
        resource_id: 'a3',
        group_ids: sharedWith,
        users: savedUsers,
        share_generation: generation,
      })
    if (req.method === 'POST' && pathname === '/api/sharing/artifact/a3/outcome')
      return outcomeResponse(await req.json())
    if (req.method === 'GET' && pathname === '/api/artifacts/people')
      return json({ data: [{ user_id: 'u2', email: 'bo@example.test', name: 'Bo' }] })
    if (req.method === 'PUT' && pathname === '/api/sharing/artifact/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return shareResponse()
    }
    if (req.method === 'PATCH' && pathname === '/api/artifacts/a3') {
      settingsCalls.push(await req.json())
      return settingsResponse()
    }
    if (req.method === 'GET' && pathname === '/api/sharing/agent/a3')
      return json({ resource_type: 'agent', resource_id: 'a3', group_ids: sharedWith, declined })
    if (req.method === 'GET' && pathname === '/api/sharing/artifact/x1')
      return json({
        resource_type: 'artifact',
        resource_id: 'x1',
        visibility: 'private',
        group_ids: [],
        users: [{ user_id: 'u1', email: 'ana@x.io', name: 'Ana', level: anaLevel }],
      })
    if (req.method === 'PUT' && pathname === '/api/sharing/artifact/x1') {
      const body = await req.json()
      calls.push({ method: 'PUT', path: pathname, body })
      return json({ resource_type: 'artifact', resource_id: 'x1', visibility: 'private' })
    }
    if (req.method === 'PUT' && pathname === '/api/v1/agents/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return readyResponse()
    }
    if (req.method === 'PUT' && pathname === '/api/sharing/agent/a3') {
      calls.push({ method: 'PUT', path: pathname, body: await req.json() })
      return shareResponse()
    }
    if (req.method === 'POST' && pathname === '/api/sharing/agent/a3/declines/seen') {
      calls.push({ method: 'POST', path: pathname, body: await req.json() })
      return seenResponse()
    }
    return json({ detail: 'not stubbed' }, 404)
  })
})

afterEach(() => vi.unstubAllGlobals())

function mount(draft: boolean, link: Partial<import('./model').OpenRequest> = {}) {
  const onClose = vi.fn()
  const onSaved = vi.fn()
  const onMarkedReady = vi.fn()
  const onDeclinesSeen = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ShareDialog
        api={createApiClient('', 'http://localhost')}
        request={{
          resourceType: 'agent',
          resourceId: 'a3',
          title: 'Scratch',
          approvalRequired: false,
          draft,
          ...link,
        }}
        onClose={onClose}
        onSaved={onSaved}
        onDeclinesSeen={onDeclinesSeen}
        onMarkedReady={onMarkedReady}
      />
    </QueryClientProvider>,
  )
  return { onClose, onSaved, onMarkedReady, onDeclinesSeen }
}

async function addFinance() {
  await userEvent.click(await screen.findByRole('combobox'))
  await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
}

async function chooseAccess(dialog: ReturnType<typeof within>, name: RegExp) {
  await userEvent.click(await dialog.findByRole('combobox', { name: 'General access' }))
  await userEvent.click(await screen.findByRole('option', { name }))
}

function mountArtifact(
  canShare = true,
  {
    publicLinks = true,
    visibility = 'instance',
  }: { publicLinks?: boolean; visibility?: string } = {},
) {
  const api = createApiClient('', 'http://localhost')
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AccessSection
        api={api}
        client={artifactDetailApi(api)}
        artifact={{
          id: 'a3',
          title: 'Report',
          content_kind: 'document',
          visibility,
          instance_audience: 'shared',
        }}
        groups={[]}
        people={[{ user_id: 'u1', name: 'Ann', level: 'read' }]}
        peopleCount={1}
        ownerLabel="Owner"
        isOwner
        brand="Agnes"
        publicLinks={publicLinks}
        canShare={canShare}
        canEditRules={canShare}
      />
    </QueryClientProvider>,
  )
}

function person(uid: string, disposition: string, data: string, level: string | null) {
  return {
    user_id: uid,
    email: `${uid}@example.test`,
    disposition,
    data,
    reason: null,
    effective_level: level,
  }
}

function answer(people: unknown[], blockers: unknown[] = []) {
  return json({ share_generation: generation, shared_data: true, refused: null, people, blockers })
}

async function pickBo(dialog: ReturnType<typeof within>) {
  await userEvent.type(
    await dialog.findByRole('combobox', { name: 'Add people or groups' }),
    'bo@example.test',
  )
  await userEvent.click(await screen.findByRole('option', { name: /Bo/ }))
}

describe('who will see the live data', () => {
  it('says it beside a picked person, saves the rest and keeps the person left out listed', async () => {
    outcomeResponse = (body) =>
      answer(
        (body as { users?: unknown[] }).users
          ? [
              person('u1', 'unchanged', 'will_see_data', 'read'),
              person('u2', 'skip', 'needs_data_approval', null),
            ]
          : [person('u1', 'unchanged', 'will_see_data', 'read')],
      )
    shareResponse = () =>
      json({
        resource_type: 'artifact',
        resource_id: 'a3',
        group_ids: [],
        users: savedUsers,
        share_generation: 1,
        outcomes: [person('u2', 'skip', 'needs_data_approval', null)],
        not_added: ['u2'],
      })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await pickBo(dialog)
    expect(await dialog.findByText('Needs data approval')).toBeVisible()
    expect(
      dialog.getByText(
        'Nothing will be saved yet. 1 person needs data approval and will be left out.',
      ),
    ).toBeVisible()
    expect(dialog.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(dialog.getByRole('combobox', { name: 'Role for Ann' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Commenter' }))
    await waitFor(() =>
      expect(dialog.getByRole('button', { name: 'Save' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    expect(await dialog.findByText('Bo was not added, needs data approval')).toBeVisible()
    expect(dialog.getByText('Some people were not added')).toBeVisible()
    expect(dialog.getByText(/An admin can allow them the data in Share/)).toBeVisible()
    expect(calls[0]?.body).toMatchObject({ skip_uncovered: true, expected_share_generation: 1 })
    await userEvent.click(dialog.getByRole('button', { name: 'Dismiss the note about Bo' }))
    expect(dialog.queryByText('Bo was not added, needs data approval')).toBeNull()
  })

  it('says why a person cannot be added and saves once they are removed', async () => {
    outcomeResponse = (body) =>
      (body as { users?: unknown[] }).users
        ? json({
            share_generation: 1,
            shared_data: true,
            refused: 'unknown_user',
            blockers: [],
            people: [
              {
                user_id: null,
                email: 'BO@example.test',
                disposition: 'skip',
                data: 'not_possible',
                reason: 'unknown_user',
              },
            ],
          })
        : answer([])
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await pickBo(dialog)
    expect(await dialog.findByText(/Cannot be added: no active account/)).toBeVisible()
    await waitFor(() =>
      expect(dialog.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-disabled', 'true'),
    )
    expect(dialog.getByText('This cannot be saved yet.')).toBeVisible()
    await userEvent.click(dialog.getByRole('button', { name: 'Remove Bo' }))
    expect(dialog.queryByText(/Cannot be added/)).toBeNull()
    expect(dialog.getByRole('button', { name: 'Done' })).toBeEnabled()
  })

  it('offers Try again and still lets you save when the check fails', async () => {
    let failing = true
    outcomeResponse = () =>
      failing
        ? json({ detail: { error: 'sharing_check_unavailable' } }, 503)
        : answer([person('u2', 'apply', 'will_see_data', 'read')])
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await pickBo(dialog)
    expect(await dialog.findByText(/couldn't check who will see the live data/)).toBeVisible()
    expect(dialog.getByRole('button', { name: 'Save' })).toBeEnabled()
    failing = false
    await userEvent.click(dialog.getByRole('button', { name: 'Try again' }))
    expect(await dialog.findByText('Will see the data')).toBeVisible()
  })

  it('reloads after a link-only save so the next save does not conflict with itself', async () => {
    settingsResponse = () => {
      generation = 3
      return json({ id: 'a3' })
    }
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await chooseAccess(dialog, /^Everyone$/)
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(settingsCalls).toHaveLength(1))
    await pickBo(dialog)
    await userEvent.click(await dialog.findByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toMatchObject({ expected_share_generation: 3 })
  })

  it('names what blocks the data for everyone once, above the list', async () => {
    outcomeResponse = () =>
      answer(
        [person('u1', 'unchanged', 'blocked', 'read')],
        [
          { kind: 'group', id: 'g_ops', name: 'Operations' },
          { kind: 'public_link', id: null, name: null },
        ],
      )
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(
      await dialog.findByText(
        /blocked for everyone, .* may not serve Operations and the public link/,
      ),
    ).toBeVisible()
  })

  it('lets an admin see the tables and allow the data in the same save', async () => {
    outcomeResponse = () =>
      json({
        share_generation: 1,
        shared_data: true,
        refused: null,
        people: [{ ...person('u1', 'unchanged', 'needs_data_approval', 'read'), user_id: 'u1' }],
        blockers: [],
        data_tables: { tables: [{ id: 't1', name: 'sales' }], fingerprint: 'fp1' },
      })
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', users: savedUsers, share_generation: 2 })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Allow data…' }))
    expect(await screen.findByText(/reads from 1 table: sales/)).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Allow data' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toMatchObject({
      approve_data: [{ user_id: 'u1', ends_at: null }],
      expected_tables: 'fp1',
      expected_share_generation: 1,
    })
  })

  it('asks an admin to choose when several people wait, and keeps the dialog open', async () => {
    const wait = (id: string) => person(id, 'unchanged', 'needs_data_approval', 'read')
    savedUsers = [
      { user_id: 'u1', email: 'ann@example.test', name: 'Ann', level: 'read' },
      { user_id: 'u2', email: 'bo@example.test', name: 'Bo', level: 'read' },
    ]
    outcomeResponse = () =>
      json({
        share_generation: 1,
        shared_data: true,
        refused: null,
        people: [wait('u1'), wait('u2')],
        blockers: [],
        data_tables: { tables: [{ id: 't1', name: 'sales' }], fingerprint: 'fp1' },
      })
    shareResponse = () => json({ resource_type: 'artifact', resource_id: 'a3', users: savedUsers })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Allow data…' }))
    expect(screen.queryByText('Discard your changes?')).toBeNull()
    expect(await screen.findByRole('button', { name: 'Allow data' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await userEvent.click(screen.getByRole('checkbox', { name: 'Bo' }))
    await userEvent.click(screen.getByRole('button', { name: 'Allow data' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toMatchObject({
      approve_data: [{ user_id: 'u2', ends_at: null }],
      users: [{ email: 'ann@example.test' }, { email: 'bo@example.test' }],
    })
  })

  it.each(['someone else saved first', 'the answer was lost'])(
    'reloads and keeps the unsaved changes when %s',
    async (why) => {
      const saved = [...savedUsers]
      shareResponse = () => {
        generation = 5
        savedUsers = [
          ...saved,
          { user_id: 'u9', email: 'cy@example.test', name: 'Cy', level: 'manage' },
        ]
        if (why === 'the answer was lost') throw new TypeError('network')
        return json({ detail: 'share_changed_since' }, 409)
      }
      mountArtifact()
      await userEvent.click(screen.getByRole('button', { name: 'Share' }))
      const dialog = within(await screen.findByRole('dialog'))
      await pickBo(dialog)
      await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
      expect(await dialog.findByText('Cy')).toBeVisible()
      expect(dialog.getByText('Bo')).toBeVisible()
      expect(await dialog.findByRole('alert')).toHaveTextContent(/Check it and save again/)
      expect(calls).toHaveLength(1)
      shareResponse = () =>
        json({ resource_type: 'artifact', resource_id: 'a3', users: savedUsers })
      await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
      await waitFor(() => expect(calls).toHaveLength(2))
      expect(calls[1]?.body).toMatchObject({
        expected_share_generation: 5,
        users: [
          { email: 'ann@example.test' },
          { email: 'bo@example.test' },
          { email: 'cy@example.test' },
        ],
      })
    },
  )
})

describe('artifact sharing panels', () => {
  it('saves people, groups and link access with the one Save', async () => {
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', group_ids: ['g_fin'] })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('button', { name: 'Remove Ann' }))
    expect(dialog.queryByRole('checkbox', { name: /comment/ })).toBeNull()
    await chooseAccess(dialog, /^Everyone$/)
    await userEvent.click(await dialog.findByRole('combobox', { name: 'Add people or groups' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toEqual({
      group_ids: ['g_fin'],
      confirm_broad_share: false,
      levels: {},
      users: [],
      skip_uncovered: true,
      expected_share_generation: 1,
    })
    await waitFor(() => expect(settingsCalls).toEqual([{ instance_audience: 'everyone' }]))
  })

  it('saves a link access change alone with the footer Save', async () => {
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(
      await dialog.findByText('Only you and the people and groups above can open it.'),
    ).toBeInTheDocument()
    await chooseAccess(dialog, /^Everyone$/)
    expect(dialog.getByText('Anyone signed in to Agnes can open it.')).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(settingsCalls).toEqual([{ instance_audience: 'everyone' }]))
    expect(calls).toHaveLength(0)
  })

  it('saves nothing when the link password is too short', async () => {
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('button', { name: 'Remove Ann' }))
    await chooseAccess(dialog, /^Public link$/)
    await userEvent.click(dialog.getByRole('checkbox', { name: /Require a password/ }))
    await userEvent.type(dialog.getByLabelText('Password'), 'short')
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    expect(await dialog.findByRole('alert')).toBeInTheDocument()
    expect(calls).toHaveLength(0)
    expect(settingsCalls).toHaveLength(0)
  })

  it('explains the live-data audience refusal and leaves link changes unsaved', async () => {
    const message = 'This share would reach people outside the live-data account’s audience.'
    const hint = 'Remove Finance or ask an admin to widen the service account’s audience.'
    shareResponse = () => json({ detail: { error: 'audience_exceeded', message, hint } }, 409)
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('combobox', { name: 'Add people or groups' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await chooseAccess(dialog, /^Everyone$/)
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    const alert = await dialog.findByRole('alert')
    expect(alert).toHaveTextContent(message)
    expect(alert).toHaveTextContent(hint)
    expect(settingsCalls).toHaveLength(0)
  })

  it('keeps General access editable and surfaces the recovery hint when the account cannot cover Everyone', async () => {
    const hint = 'Choose the Operations group or contact its data admin.'
    settingsResponse = () => json({ detail: { error: 'audience_exceeded', hint } }, 409)
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await chooseAccess(dialog, /^Everyone$/)
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(settingsCalls).toHaveLength(1))
    expect(await dialog.findByText(hint, { exact: false })).toBeVisible()
    expect(dialog.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('keeps its own save for comment rules when the viewer can edit rules but not share', async () => {
    const api = createApiClient('', 'http://localhost')
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <AccessSection
          api={api}
          client={artifactDetailApi(api)}
          artifact={{
            id: 'a3',
            title: 'Report',
            content_kind: 'document',
            visibility: 'instance',
            instance_audience: 'shared',
          }}
          groups={[]}
          people={[]}
          peopleCount={0}
          ownerLabel="Owner"
          isOwner
          brand="Agnes"
          publicLinks
          canShare={false}
          canEditRules
        />
      </QueryClientProvider>,
    )
    await userEvent.click(
      screen.getByRole('checkbox', { name: /Anyone who can open it may comment/ }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Save collaboration settings' }))
    await waitFor(() => expect(settingsCalls).toHaveLength(1))
  })

  it('allows people sharing without any available groups', async () => {
    groupsResponse = () => json([])
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(
      await dialog.findByRole('combobox', { name: 'Add people or groups' }),
    ).toBeInTheDocument()
    await userEvent.click(await dialog.findByRole('button', { name: 'Remove Ann' }))
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toEqual({
      confirm_broad_share: false,
      users: [],
      skip_uncovered: true,
      expected_share_generation: 1,
    })
  })

  it('retains the group draft after a failed save so it can be retried', async () => {
    shareResponse = () => json({ detail: 'unavailable' }, 500)
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await userEvent.click(await dialog.findByRole('combobox', { name: 'Add people or groups' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    expect(await dialog.findByRole('alert')).toHaveTextContent("Sharing couldn't be saved")
    expect(dialog.getByRole('button', { name: /^Save( groups)?$/ })).toBeEnabled()
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', group_ids: ['g_fin'] })
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]?.body).toEqual(calls[0]?.body)
  })

  it('shows a public artifact as private, with nothing to save, when public links are off', async () => {
    mountArtifact(true, { publicLinks: false, visibility: 'public' })
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByRole('combobox', { name: 'General access' })).toHaveTextContent(
      'Only people with access',
    )
    expect(dialog.getByText(/Public links are turned off here/)).toBeInTheDocument()
    expect(dialog.queryByRole('checkbox', { name: /Require a password/ })).toBeNull()
    expect(dialog.getByRole('button', { name: 'Done' })).toBeInTheDocument()
    await chooseAccess(dialog, /^Everyone$/)
    await userEvent.click(dialog.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(settingsCalls).toEqual([{ instance_audience: 'everyone' }]))
  })

  it('keeps comment rules out of Share and editable on the page', async () => {
    mountArtifact()
    expect(
      screen.getByRole('checkbox', { name: /Anyone who can open it may comment/ }),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await dialog.findByRole('combobox', { name: 'General access' })
    expect(dialog.queryByText('Collaboration settings')).toBeNull()
    expect(dialog.queryByText(/gets Reader access/)).toBeNull()
  })

  it('adds a person and a group from the one field and lists them together', async () => {
    shareResponse = () =>
      json({ resource_type: 'artifact', resource_id: 'a3', group_ids: ['g_fin'] })
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    const field = await dialog.findByRole('combobox', { name: 'Add people or groups' })
    await userEvent.type(field, 'bo')
    await userEvent.click(await screen.findByRole('option', { name: /Bo/ }))
    await userEvent.click(dialog.getByRole('combobox', { name: 'Add people or groups' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Finance' }))
    const list = within(
      dialog.getByRole('heading', { name: 'Who has access' }).parentElement!.parentElement!,
    )
    expect(list.getByText('Finance')).toBeInTheDocument()
    expect(list.getByText('Bo')).toBeInTheDocument()
    expect(list.getByText('Ann')).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: /^Save( groups)?$/ }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]?.body).toMatchObject({ group_ids: ['g_fin'] })
    expect(calls[0]?.body).toMatchObject({
      users: [
        { email: 'ann@example.test', level: 'read' },
        { email: 'bo@example.test', level: 'read' },
      ],
    })
  })

  it('keeps the end date out of the row until it is asked for', async () => {
    mountArtifact()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    const dialog = within(await screen.findByRole('dialog'))
    await dialog.findByText('Ann')
    expect(dialog.queryByRole('button', { name: /Add end date/ })).toBeNull()
    expect(dialog.queryByLabelText('Access ends for Ann')).toBeNull()
    await userEvent.click(dialog.getByRole('button', { name: 'Add an access end date for Ann' }))
    expect(dialog.getByLabelText('Access ends for Ann')).toBeInTheDocument()
    await userEvent.click(dialog.getByRole('button', { name: 'Cancel' }))
    expect(dialog.queryByLabelText('Access ends for Ann')).toBeNull()
    expect(dialog.queryByRole('button', { name: 'Comment settings' })).toBeNull()
  })

  it('shows direct access from page context and opens its shared people editor', async () => {
    mountArtifact()
    expect(screen.getByText('Ann')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Share' }))
    expect(
      await screen.findByRole('combobox', { name: 'Add people or groups' }),
    ).toBeInTheDocument()
  })
})

describe('ShareDialog on a draft agent', () => {
  it('says saving marks it ready, and cancelling changes nothing', async () => {
    const { onClose } = mount(true)
    expect(await screen.findByText('Saving shares it and marks it ready.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls).toEqual([])
  })

  it('does not say it for an agent that is already ready', async () => {
    mount(false)
    await screen.findByRole('combobox')
    expect(screen.queryByText('Saving shares it and marks it ready.')).toBeNull()
  })

  it('marks it ready, then saves the share, when a group is added', async () => {
    const { onSaved, onMarkedReady } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3', '/api/sharing/agent/a3'])
    expect(calls[0]?.body).toEqual({ status: 'ready' })
    expect(calls[1]?.body).toMatchObject({ group_ids: ['g_fin'] })
    expect(onMarkedReady).toHaveBeenCalledTimes(1)
  })

  it('puts the agent back to draft when the sharing save fails', async () => {
    shareResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual([
      '/api/v1/agents/a3',
      '/api/sharing/agent/a3',
      '/api/v1/agents/a3',
    ])
    expect(calls[2]?.body).toEqual({ status: 'draft' })
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('does not mark it ready when saving only removes a group', async () => {
    sharedWith = ['g_fin']
    const { onSaved, onMarkedReady } = mount(true)
    await userEvent.click(await screen.findByRole('button', { name: 'Remove Finance' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => c.path)).toEqual(['/api/sharing/agent/a3'])
    expect(onMarkedReady).not.toHaveBeenCalled()
  })

  it('keeps the dialog open with a link to the agent when the agent has no role yet', async () => {
    readyResponse = () =>
      json(
        { detail: { code: 'agent_not_ready_to_publish', message: 'needs a name and a role' } },
        400,
      )
    const { onSaved, onMarkedReady } = mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText('Say what “Scratch” is for in its panel before you share it.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open the agent' })).toBeInTheDocument()
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3'])
    expect(onSaved).not.toHaveBeenCalled()
    expect(onMarkedReady).not.toHaveBeenCalled()
  })

  it('shows any other mark-ready failure as the dialog error', async () => {
    readyResponse = () => json({ detail: 'Server hiccup' }, 500)
    mount(true)
    await addFinance()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not mark the agent ready')
    expect(calls.map((c) => c.path)).toEqual(['/api/v1/agents/a3'])
  })
})

describe('ShareDialog Got it on a declined group', () => {
  beforeEach(() => {
    declined = [{ group_id: 'g_fin', group_name: 'Finance', note: 'Not this quarter.' }]
  })

  const gotIt = async () =>
    userEvent.click(await screen.findByRole('button', { name: 'Got it, keep Finance declined' }))

  it('stages the clear until Save and can be undone', async () => {
    mount(false)
    await gotIt()
    expect(screen.getByText('Will be cleared')).toBeInTheDocument()
    expect(screen.getByText('Saving clears 1 decline.')).toBeInTheDocument()
    expect(calls).toEqual([])
    await userEvent.click(screen.getByRole('button', { name: 'Undo Finance' }))
    expect(screen.getByRole('button', { name: 'Ask again Finance' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Done' })).toBeInTheDocument()
  })

  it('discards the clear on Cancel', async () => {
    const { onClose, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Discard' }))
    expect(onClose).toHaveBeenCalled()
    expect(calls).toEqual([])
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })

  it('clears it on Save without a sharing save when nothing else changed', async () => {
    const { onClose, onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls).toEqual([
      { method: 'POST', path: '/api/sharing/agent/a3/declines/seen', body: { group_id: 'g_fin' } },
    ])
    expect(onDeclinesSeen).toHaveBeenCalledTimes(1)
    expect(onSaved).not.toHaveBeenCalled()
  })

  it('clears it together with the sharing save', async () => {
    sharedWith = ['everyone']
    const { onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'PUT /api/sharing/agent/a3',
      'POST /api/sharing/agent/a3/declines/seen',
    ])
    expect(onDeclinesSeen).toHaveBeenCalledTimes(1)
  })

  it('reports a completed share when clearing the decline fails', async () => {
    sharedWith = ['everyone']
    seenResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'PUT /api/sharing/agent/a3',
      'POST /api/sharing/agent/a3/declines/seen',
    ])
  })

  it('keeps the decline when the sharing save fails', async () => {
    sharedWith = ['everyone']
    shareResponse = () => json({ detail: 'nope' }, 500)
    const { onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Everyone' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(['PUT /api/sharing/agent/a3'])
    expect(onSaved).not.toHaveBeenCalled()
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })

  it('keeps the dialog open with an error when clearing fails', async () => {
    seenResponse = () => json({ detail: 'nope' }, 500)
    const { onClose, onSaved, onDeclinesSeen } = mount(false)
    await gotIt()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't clear the decline")
    expect(screen.getByText('Will be cleared')).toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
    expect(onSaved).not.toHaveBeenCalled()
    expect(onDeclinesSeen).not.toHaveBeenCalled()
  })
})

describe('ShareDialog on an artifact that edits its own people', () => {
  function mountArtifact() {
    const onSaved = vi.fn()
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ShareDialog
          api={createApiClient('', 'http://localhost')}
          request={{ resourceType: 'artifact', resourceId: 'x1', title: 'Q3', editPeople: true }}
          onClose={vi.fn()}
          onSaved={onSaved}
          onDeclinesSeen={vi.fn()}
          extra={(people) => (
            <div>
              {people.people.map((p) => (
                <span key={p.id}>{`${p.name} as ${p.level}`}</span>
              ))}
              <button
                type="button"
                onClick={() =>
                  people.add({ id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' })
                }
              >
                Add Bo
              </button>
              <button type="button" onClick={() => people.setLevel('u2', 'contribute')}>
                Make Bo a commenter
              </button>
            </div>
          )}
        />
      </QueryClientProvider>,
    )
    return { onSaved }
  }

  it('holds Save while an access request answer is saving, then takes in the new access', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <ShareDialog
          api={createApiClient('', 'http://localhost')}
          request={{ resourceType: 'artifact', resourceId: 'x1', title: 'Q3', editPeople: true }}
          onClose={vi.fn()}
          onSaved={vi.fn()}
          onDeclinesSeen={vi.fn()}
          lead={(controls) => (
            <div>
              <button type="button" onClick={controls.begin}>
                Answer a request
              </button>
              <button type="button" onClick={() => void controls.end(true)}>
                Answer saved
              </button>
            </div>
          )}
          extra={(people) => (
            <div>
              {people.people.map((p) => (
                <span key={p.id}>{`${p.name} as ${p.level}`}</span>
              ))}
              <button
                type="button"
                onClick={() =>
                  people.add({ id: 'u2', email: 'bo@x.io', name: 'Bo', level: 'read' })
                }
              >
                Add Bo
              </button>
            </div>
          )}
        />
      </QueryClientProvider>,
    )
    await screen.findByText('Ana as contribute')
    await userEvent.click(screen.getByRole('button', { name: 'Add Bo' }))
    await userEvent.click(screen.getByRole('button', { name: 'Answer a request' }))
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(save)
    expect(calls).toEqual([])
    anaLevel = 'manage'
    await userEvent.click(screen.getByRole('button', { name: 'Answer saved' }))
    expect(await screen.findByText('Ana as manage')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
  })

  it('lists each person once, editable, and not as a locked row', async () => {
    mountArtifact()
    expect(await screen.findByText('Ana as contribute')).toBeInTheDocument()
    expect(screen.queryByText(/Shared with them directly/)).toBeNull()
  })

  it('counts added people and role changes as changes and saves them in one request', async () => {
    const { onSaved } = mountArtifact()
    await screen.findByText('Ana as contribute')
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Add Bo' }))
    await userEvent.click(screen.getByRole('button', { name: 'Make Bo a commenter' }))
    expect(screen.getByText('Saving adds 1 person.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(calls).toEqual([
      {
        method: 'PUT',
        path: '/api/sharing/artifact/x1',
        body: {
          confirm_broad_share: false,
          skip_uncovered: true,
          users: [
            { email: 'ana@x.io', level: 'contribute' },
            { email: 'bo@x.io', level: 'contribute' },
          ],
        },
      },
    ])
  })
})

describe('an unsent draft beside the dialog', () => {
  it('guards a tab reload or close while the draft note is set', async () => {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { unsaved_changes_guard: true } })
    document.body.append(bootstrap)
    const listen = vi.spyOn(window, 'addEventListener')
    try {
      render(
        <QueryClientProvider
          client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
        >
          <ShareDialog
            api={createApiClient('', 'http://localhost')}
            request={{ resourceType: 'agent', resourceId: 'a3', title: 'Scratch' }}
            onClose={vi.fn()}
            onSaved={vi.fn()}
            onDeclinesSeen={vi.fn()}
            draftNote="Guest invitation not sent yet."
          />
        </QueryClientProvider>,
      )
      expect(await screen.findByText('Guest invitation not sent yet.')).toBeVisible()
      expect(listen).toHaveBeenCalledWith('beforeunload', expect.any(Function))
    } finally {
      listen.mockRestore()
      bootstrap.remove()
    }
  })
})

describe('copying a link while another version is on screen', () => {
  const link = {
    linkUrl: 'https://agnes.example.com/a/brisk-otter',
    linkTitle: 'Scratch',
  }

  it('says the plain link opens the latest and offers the version on screen as its own button', async () => {
    mount(false, {
      ...link,
      linkVersion: {
        showing: 3,
        current: 5,
        currentIsNewest: true,
        url: 'https://hub.example.com/p/s1/v/3',
      },
    })
    expect(
      await screen.findByText('You’re reading v3. Copy link opens the latest version, v5.'),
    ).toBeTruthy()
    await waitFor(() =>
      expect(
        (screen.getByRole('button', { name: 'Copy link to v3' }) as HTMLButtonElement).disabled,
      ).toBe(false),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy link to v3' }))
    expect(copies.copyTitledLink).toHaveBeenCalledWith(
      'https://hub.example.com/p/s1/v/3',
      'Scratch (v3)',
      expect.objectContaining({ copied: expect.stringMatching(/^Link to v3 copied\./) }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(copies.copyTitledLink).toHaveBeenLastCalledWith(
      link.linkUrl,
      'Scratch',
      expect.anything(),
    )
  })

  it('names the version readers see when an older one is the current version', async () => {
    mount(false, {
      ...link,
      linkVersion: { showing: 3, current: 4, currentIsNewest: false, url: 'u' },
    })
    expect(
      await screen.findByText('You’re reading v3. Copy link opens v4, the version readers see.'),
    ).toBeTruthy()
  })

  it('offers no pinned link to a version readers cannot open yet', async () => {
    mount(false, {
      ...link,
      linkVersion: { showing: 5, current: 4, currentIsNewest: false, url: null },
    })
    expect(
      await screen.findByText('You’re reading v5. Copy link opens v4, the version readers see.'),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Copy link to v/ })).toBeNull()
  })

  it('stays as it was on the version the link opens', async () => {
    mount(false, link)
    await screen.findByRole('button', { name: 'Copy link' })
    expect(screen.queryByRole('button', { name: /Copy link to v/ })).toBeNull()
    expect(screen.queryByText(/You’re reading v/)).toBeNull()
  })
})
