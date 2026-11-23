import { focusManager } from '@tanstack/react-query'
import userEvent from '@testing-library/user-event'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  CONSENT,
  LENDER_ID,
  DEFINITION_V2,
  READINESS_RED,
  RUN_LIVE,
  RUN_LIVE_DETAIL,
  RUN_TEST,
  SHOW,
  VERSION_1,
  WF_ID,
} from '../../features/workflows/testing/fixtures'
import {
  bodyOf,
  json,
  OWNER,
  renderAt,
  requestsTo,
  stubFetch,
} from '../../features/workflows/testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({
    nodes,
    onOpen,
    insertMenu,
  }: {
    nodes: { id: string; title: string; openable?: boolean }[]
    onOpen: (id: string) => void
    insertMenu?: unknown
  }) => (
    <ul data-testid="diagram" data-editable={insertMenu ? 'yes' : 'no'}>
      {nodes.map((node) => (
        <li key={node.id}>
          {node.openable ? (
            <button type="button" onClick={() => onOpen(node.id)}>
              {`Diagram step ${node.title}`}
            </button>
          ) : (
            node.title
          )}
        </li>
      ))}
    </ul>
  ),
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`
const HEAD_ACTIVE = () => json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' })
const check = (over: Record<string, unknown>) => ({
  code: 'mutating_tool_not_granted',
  status: 'red',
  kind: 'local',
  message: 'Step post may not post a comment',
  path: '',
  subject: 'linear.create_comment',
  ...over,
})
const FORBIDDEN = () => json({ detail: { error: 'insufficient_level', message: 'no' } }, 403)
const READER = { id: 'u-reader', email: 'reader@example.com' }
const PREVIEW = `/api/workflows/${WF_ID}/edits/preview`
const CATALOGUE = {
  workflow: {
    fields: [
      { key: 'goal', label: 'Goal', help: 'The one sentence.', control: 'text', required: true },
    ],
    structure: [],
    yaml_only: [],
  },
  kinds: {
    agent: {
      label: 'Agent',
      fields: [
        {
          key: 'task',
          label: 'Task',
          help: 'What the agent does.',
          control: 'multiline',
          required: false,
        },
      ],
      structure: [],
      yaml_only: [],
    },
  },
  insertable: [{ kind: 'agent', label: 'Agent' }],
}
const DSL = () => json({ contracts: [], editor: CATALOGUE })
const PREVIEWS = async (req: Request) => {
  const body = (await req.json()) as { ops: unknown[] }
  return json({
    base_version: 2,
    head_version: 2,
    definition: DEFINITION_V2,
    valid: true,
    errors: [],
    warnings: [],
    yaml: 'workflow: support-watch\n',
    changes: { steps: [], other: body.ops.length > 0 ? ['goal'] : [] },
    ops: [],
    scope: {},
  })
}
const OLD_FIRST = (req: Request) =>
  new URL(req.url).searchParams.get('version') === '1'
    ? json({
        ...SHOW,
        version: {
          ...VERSION_1.version,
          definition: {
            workflow: 'support-watch',
            goal: 'Old goal',
            do: [{ read: { agent: 'a', task: 'Old task' } }],
          },
        },
      })
    : json(SHOW)

describe('Workflow detail', () => {
  it('hands the saved definition to the diagram and lists every step', async () => {
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}`]: HEAD_ACTIVE })
    expect(await screen.findByRole('heading', { name: 'Support watch' })).toBeInTheDocument()
    const source = (await screen.findByTestId('diagram')).textContent ?? ''
    for (const step of ['Read', 'Decide?', 'Ask', 'Notify']) expect(source).toContain(step)
    for (const path of ['Read', 'Decide', 'Decide › Ask', 'Notify'])
      expect(screen.getAllByText(path).length).toBeGreaterThan(0)
  })

  it('lets an editor change a picked step beside the diagram, with no Edit to press', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: HEAD_ACTIVE,
      'GET /api/workflows/dsl': DSL,
      [`POST ${PREVIEW}`]: PREVIEWS,
    })
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'yes')
    expect(screen.getByRole('heading', { name: 'Workflow diagram' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Diagram step Read' }))
    const panel = await screen.findByRole('dialog', { name: 'Read' })
    const task = await within(panel).findByRole('textbox', { name: /Task/ })
    expect(task).toHaveValue('Read the new comments and mark the real problems')
    await userEvent.type(task, '!')
    expect(await screen.findByText('Changes to version 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save as a new version' })).toBeInTheDocument()
    expect(screen.getByLabelText('Run shown')).toBeDisabled()
    expect(screen.getByLabelText('Run shown')).toHaveAccessibleDescription(
      'Save or cancel your changes to show a run.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Diagram step Notify' }))
    expect(await screen.findByRole('dialog', { name: 'Notify' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Read' })).toBeNull()
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(screen.getByText('Changes to version 2')).toBeInTheDocument()
  })

  it('says there is nothing to draw before the first save, and checks no changes', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({ ...SHOW, active_version: null, versions: [], version: null }),
    })
    expect(
      await screen.findByText(
        'This workflow has no saved version yet, so there is nothing to draw.',
      ),
    ).toBeInTheDocument()
    expect(requestsTo('POST', PREVIEW)).toHaveLength(0)
  })

  it('saves the changes as a new version and goes back to the plain diagram header', async () => {
    let head = 2
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({
          ...SHOW,
          active_version: 2,
          versions: [
            ...(head === 3
              ? [{ ...SHOW.versions[0]!, version_number: 3, digest: 'sha256:3' }]
              : []),
            ...SHOW.versions,
          ],
          version: { ...SHOW.version!, version_number: head },
        }),
      'GET /api/workflows/dsl': DSL,
      [`POST ${PREVIEW}`]: PREVIEWS,
      [`POST /api/workflows/${WF_ID}/versions`]: () => {
        head = 3
        return json(
          {
            version_number: 3,
            digest: 'sha256:3',
            created_by: OWNER.id,
            created_at: '2026-10-21T09:00:00Z',
            contract_drift: [],
          },
          201,
        )
      },
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Diagram step Read' }))
    const panel = await screen.findByRole('dialog', { name: 'Read' })
    await userEvent.type(await within(panel).findByRole('textbox', { name: /Task/ }), '!')
    const save = () => screen.getByRole('button', { name: 'Save as a new version' })
    await waitFor(() => expect(save()).not.toHaveAttribute('aria-disabled', 'true'), {
      timeout: 3000,
    })
    fireEvent.click(save())
    const dialog = await screen.findByRole('dialog', { name: 'Save as a new version' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save as a new version' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/versions`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/versions`)).toMatchObject({
      base_version: 2,
    })
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Save as a new version' })).toBeNull(),
    )
    expect(await screen.findByRole('heading', { name: 'Workflow diagram' })).toBeInTheDocument()
    expect(screen.queryByText('Changes to version 2')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
    expect(screen.getByLabelText('Run shown')).not.toBeDisabled()
  })

  it('gives a reader the same panels with nothing to change, and says why', async () => {
    renderAt(
      PAGE,
      {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({ ...SHOW, active_version: 2, can_manage: false }),
        'GET /api/workflows/dsl': DSL,
      },
      READER,
    )
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'no')
    expect(
      screen.getByText(
        /Select a step to see its details\. Only the owner and the workflow’s Editors change it\./,
      ),
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Diagram step Read' }))
    const panel = await screen.findByRole('dialog', { name: 'Read' })
    expect(
      await within(panel).findByText('Read the new comments and mark the real problems'),
    ).toBeInTheDocument()
    expect(within(panel).queryAllByRole('textbox')).toHaveLength(0)
    expect(requestsTo('POST', PREVIEW)).toHaveLength(0)
    expect(screen.getAllByText('Decide › Ask').length).toBeGreaterThan(0)
  })

  it('says a trashed workflow cannot be changed, even to its editor', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({ ...SHOW, active_version: 2, artifact_status: 'trashed' }),
    })
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'no')
    expect(
      screen.getByText(/This workflow is in the trash, so it cannot be changed\./),
    ).toBeInTheDocument()
    expect(requestsTo('POST', PREVIEW)).toHaveLength(0)
  })

  it('shows an editor an older version read-only and offers the newest one to change', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: OLD_FIRST,
      [`POST ${PREVIEW}`]: PREVIEWS,
    })
    expect(await screen.findByText('Old goal')).toBeInTheDocument()
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'no')
    expect(
      screen.getByText(/Changes start from the newest version, version 2\./),
    ).toBeInTheDocument()
    expect(screen.queryByText('Version 2 is newer than the active version.')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Edit the newest version' }))
    expect(await screen.findByText(/Every real problem raised/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('diagram')).toHaveAttribute('data-editable', 'yes'),
    )
    expect(screen.queryByRole('button', { name: 'Edit the newest version' })).toBeNull()
  })

  it('opens the newest version with no run, and draws a run only once one is picked', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: HEAD_ACTIVE,
      [`GET /api/workflows/${WF_ID}/runs`]: () =>
        json({ data: [{ ...RUN_LIVE, id: 'run-new', definition_version: 2 }] }),
      [`GET /api/workflow-runs/run-new`]: () =>
        json({
          ...RUN_LIVE_DETAIL,
          run: { ...RUN_LIVE, id: 'run-new', definition_version: 2 },
          reduced: false,
          console: { definition_version: 2, definition: DEFINITION_V2, field_origins: {} },
        }),
      [`POST ${PREVIEW}`]: PREVIEWS,
    })
    const user = userEvent.setup()
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'yes')
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/runs`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('limit') === '1')).toBe(false)
    expect(requestsTo('GET', '/api/workflow-runs/run-new')).toHaveLength(0)
    await user.click(await screen.findByLabelText('Run shown'))
    await user.click((await screen.findAllByRole('option'))[1]!)
    await waitFor(() =>
      expect(requestsTo('GET', '/api/workflow-runs/run-new').length).toBeGreaterThan(0),
    )
    await waitFor(() =>
      expect(screen.getByTestId('diagram')).toHaveAttribute('data-editable', 'no'),
    )
    expect(screen.getByText(/A run is shown; pick No run above the diagram/)).toBeInTheDocument()
    await user.click(screen.getByLabelText('Run shown'))
    await user.click(await screen.findByRole('option', { name: 'No run' }))
    await waitFor(() =>
      expect(screen.getByTestId('diagram')).toHaveAttribute('data-editable', 'yes'),
    )
  })

  it('checks the shown version, and asks the connections only on request', async () => {
    renderAt(`${PAGE}?tab=readiness`)
    expect(
      await screen.findByText(/has to acknowledge that Support Desk comments/),
    ).toBeInTheDocument()
    const asked = () =>
      requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked().every((url) => url.searchParams.get('probe') === 'false')).toBe(true)
    expect(asked().every((url) => url.searchParams.get('version') === '2')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Check connections' }))
    expect(await screen.findByText('Slack did not answer')).toBeInTheDocument()
    expect(asked().some((url) => url.searchParams.get('probe') === 'true')).toBe(true)
  })

  it('activates the latest version only after every disclosure is acknowledged', async () => {
    renderAt(PAGE, {
      [`POST /api/workflows/${WF_ID}/activation`]: () =>
        json({
          id: 'a-1',
          artifact_id: WF_ID,
          version_number: 2,
          definition_digest: 'sha256:2',
          owner_user_id: OWNER.id,
          activated_by: OWNER.id,
          authority_epoch: 2,
          state: 'active',
          acknowledgements: [],
          activated_at: '2026-10-27T10:00:00Z',
        }),
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    expect(confirm).toBeDisabled()
    expect(
      within(dialog).getByText('What changes compared with the active version 1'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('Changed step: Notify')).toBeInTheDocument()
    expect(
      await within(dialog).findByText(
        /Runs of version 1 that are still going stop at their next step/,
      ),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        'Scheduled runs (every 3 hours, counted from activation) will use this version.',
      ),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/webhook/)).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/will no longer start runs/)).not.toBeInTheDocument()
    expect(within(dialog).getByText('Where data goes (required)')).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        'Tick each item to confirm. Activate stays off until all are ticked.',
      ),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('Why are you activating it? (required)')).toBeInTheDocument()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: '  Ship it  ' } })
    expect(confirm).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('checkbox'))
    await waitFor(() => expect(confirm).toBeEnabled())
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('version') === '2')).toBe(true)
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/activation`)).toEqual({
      version: 2,
      acknowledged: ['pair-1'],
      note: 'Ship it',
      expected_active_activation_id: 'a-1',
    })
  })

  it('returns to an earlier version from the versions table and shows its note afterwards', async () => {
    let activated = false
    const shown = () => ({
      ...SHOW,
      active_version: activated ? 1 : 2,
      active_activation_id: activated ? 'a-3' : 'a-2',
      versions: SHOW.versions.map((v) =>
        v.version_number === 1 && activated
          ? {
              ...v,
              last_activation: {
                activation_id: 'a-3',
                activated_at: '2026-10-27T10:00:00Z',
                activated_by: OWNER.id,
                note: 'Back to the stable one',
                state: 'active',
              },
            }
          : v,
      ),
    })
    renderAt(`${PAGE}?tab=definition`, {
      [`GET /api/workflows/${WF_ID}`]: () => json(shown()),
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({ ...READINESS_RED, current_activation_id: 'a-2' }),
      [`POST /api/workflows/${WF_ID}/activation`]: () => {
        activated = true
        return json({
          id: 'a-3',
          artifact_id: WF_ID,
          version_number: 1,
          definition_digest: 'sha256:1',
          owner_user_id: OWNER.id,
          activated_by: OWNER.id,
          authority_epoch: 2,
          state: 'active',
          acknowledgements: [],
          activated_at: '2026-10-27T10:00:00Z',
          note: 'Back to the stable one',
        })
      },
    })
    const trigger = await screen.findByRole('button', { name: 'Actions for version 1' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Activate this version' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Return to version 1?')).toBeInTheDocument()
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), {
      target: { value: 'Back to the stable one' },
    })
    const confirm = within(dialog).getByRole('button', { name: 'Return to version 1' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/activation`)).toMatchObject({
      version: 1,
      expected_active_activation_id: 'a-2',
    })
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('version') === '1')).toBe(true)
    expect(await screen.findByText(/Back to the stable one/)).toBeInTheDocument()
  })

  it('shows why an earlier version cannot be returned to and keeps confirm disabled', async () => {
    renderAt(`${PAGE}?tab=definition`, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' }),
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({
          ...READINESS_RED,
          current_activation_id: 'a-2',
          checks: [
            {
              code: 'contract_drift',
              status: 'red',
              kind: 'local',
              message: 'action slack.post_message has changed since the version was saved',
              path: '',
              subject: 'slack.post_message',
            },
          ],
        }),
    })
    const trigger = await screen.findByRole('button', { name: 'Actions for version 1' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Activate this version' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      await within(dialog).findByText(
        'action slack.post_message has changed since the version was saved',
      ),
    ).toBeInTheDocument()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Back' } })
    expect(within(dialog).getByRole('button', { name: 'Return to version 1' })).toBeDisabled()
  })

  it('says so when the version to activate cannot be loaded to list what changes', async () => {
    renderAt(`${PAGE}?tab=definition`, {
      [`GET /api/workflows/${WF_ID}`]: (req) =>
        new URL(req.url).searchParams.get('version') === '1'
          ? json({ detail: { error: 'boom', message: 'x' } }, 500)
          : json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' }),
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({ ...READINESS_RED, current_activation_id: 'a-2' }),
    })
    const trigger = await screen.findByRole('button', { name: 'Actions for version 1' })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Activate this version' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      await within(dialog).findByText('Could not load version 1 to list what changes.'),
    ).toBeInTheDocument()
    expect(within(dialog).getByRole('textbox')).toBeEnabled()
  })

  describe.each([
    ['the dialog first, then the version in the Definition tab', true],
    ['the version in the Definition tab first, then the dialog', false],
  ])('%s', (_name, dialogFirst) => {
    it('shows the version and lists what changes without a crash', async () => {
      renderAt(`${PAGE}?tab=definition`, {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' }),
        [`GET /api/workflows/${WF_ID}/readiness`]: () =>
          json({ ...READINESS_RED, current_activation_id: 'a-2' }),
      })
      const openMenu = async (item: string) => {
        const trigger = await screen.findByRole('button', { name: 'Actions for version 1' })
        trigger.focus()
        fireEvent.keyDown(trigger, { key: 'Enter' })
        fireEvent.click(await screen.findByRole('menuitem', { name: item }))
      }
      const listsChanges = async () => {
        const dialog = await screen.findByRole('dialog')
        expect(
          await within(dialog).findByText(/Runs of version 2 that are still going stop/),
        ).toBeInTheDocument()
        expect(within(dialog).queryByText(/Could not load version/)).not.toBeInTheDocument()
        fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
      }
      const showsVersion = async () => {
        await openMenu('Show this version')
        expect(await screen.findByLabelText('Definition of version 1')).toBeInTheDocument()
      }
      await screen.findByRole('button', { name: 'Actions for version 1' })
      if (dialogFirst) {
        await openMenu('Activate this version')
        await listsChanges()
        await showsVersion()
      } else {
        await showsVersion()
        await openMenu('Activate this version')
        await listsChanges()
      }
    })
  })

  it('keeps confirm disabled and shows the error when the target version cannot be checked', async () => {
    let calls = 0
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () => {
        calls += 1
        return calls === 1
          ? json(READINESS_RED)
          : json({ detail: { error: 'boom', message: 'The check could not run' } }, 500)
      },
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('The check could not run')).toBeInTheDocument()
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    expect(within(dialog).getByRole('button', { name: 'Activate version 2' })).toBeDisabled()
  })

  it('counts the note in characters, not UTF-16 units', async () => {
    renderAt(PAGE)
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    const note = within(dialog).getByRole('textbox')
    fireEvent.change(note, { target: { value: '😀'.repeat(500) } })
    expect(within(dialog).getByText('500 / 500')).toBeInTheDocument()
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.change(note, { target: { value: '😀'.repeat(501) } })
    await waitFor(() => expect(confirm).toBeDisabled())
  })

  it('disables activation with the reason while a check is red', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({
          ...READINESS_RED,
          checks: [
            {
              code: 'connection_missing',
              status: 'red',
              kind: 'local',
              message: 'no connection named slack is set up',
              path: '',
              subject: 'slack',
            },
          ],
          blocking_count: 1,
        }),
    })
    const button = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(button).toBeDisabled())
    const reason = await screen.findByRole('link', { name: '1 check needs attention' })
    expect(reason).toHaveAttribute('href', `/workflows/${WF_ID}?tab=readiness&version=2`)
  })

  it('says the readiness check failed and offers to check again', async () => {
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}/readiness`]: () => json({ detail: 'x' }, 500) })
    expect(await screen.findByText('Could not check readiness - try again')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Check again' })).toBeInTheDocument()
  })

  it('does not call a confirmation-only report blocked', async () => {
    renderAt(`${PAGE}?tab=readiness`)
    expect(
      await screen.findByText('All checks passed. Confirm 1 disclosure when activating.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Confirm when activating')).toBeInTheDocument()
    expect(screen.queryByText(/did not pass/)).not.toBeInTheDocument()
  })

  it('counts the checks that need attention when something blocks', async () => {
    renderAt(`${PAGE}?tab=readiness`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({ ...READINESS_RED, blocking_count: 2, to_confirm_count: 0 }),
    })
    expect(await screen.findByText(/2 checks need attention for version 2/)).toBeInTheDocument()
  })

  it('shows affected steps and a fix button, and never a button for an outside link', async () => {
    renderAt(`${PAGE}?tab=readiness&version=2`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({
          ...READINESS_RED,
          blocking_count: 4,
          checks: [
            check({
              steps: [{ id: 'post', label: 'Post to linear' }],
              fix_text: 'Ask an admin to grant the tool',
              fix_link: '/admin/mcp-tools/t1/grants',
            }),
            check({ code: 'connection_unknown', message: 'Elsewhere', fix_link: '//evil.example' }),
            check({ code: 'backslash_link', message: 'Backslash', fix_link: '/\\evil.example' }),
            check({ code: 'space_link', message: 'Spaced', fix_link: '/admin/x y' }),
          ],
        }),
    })
    expect(await screen.findByText('Affects: Post to linear')).toBeInTheDocument()
    expect(screen.getByText('Ask an admin to grant the tool')).toBeInTheDocument()
    const fixes = screen.getAllByRole('link', { name: 'Fix this' })
    expect(fixes).toHaveLength(1)
    expect(fixes[0]).toHaveAttribute('href', '/admin/mcp-tools/t1/grants')
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.every((url) => url.searchParams.get('version') === '2')).toBe(true)
  })

  it('opens the activation for exactly the linked version once, unchecked, and consumes the link', async () => {
    const saved = (version: number) => ({
      version_number: version,
      digest: `sha256:${version}`,
      created_by: OWNER.id,
      created_at: '2026-10-20T09:00:00Z',
      contract_drift: [],
    })
    const rendered = renderAt(`${PAGE}?activate=2`, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({
          ...SHOW,
          versions: [saved(3), saved(2), saved(1)],
          version: { ...SHOW.version, version_number: 3, digest: 'sha256:3' },
        }),
    })
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Activate version 2?')).toBeInTheDocument()
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    expect(within(dialog).getByRole('checkbox')).not.toBeChecked()
    await waitFor(() => expect(rendered.router.state.location.searchStr).not.toContain('activate'))
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('version') === '2')).toBe(true)
    expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(rendered.router.state.location.searchStr).not.toContain('activate')
  })

  it('says a linked version does not exist instead of opening another one', async () => {
    renderAt(`${PAGE}?activate=9`)
    expect(
      await screen.findByText('Version 9 does not exist, so nothing was opened.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('lists every blocking check with its fix when activation is refused', async () => {
    renderAt(PAGE, {
      [`POST /api/workflows/${WF_ID}/activation`]: () =>
        json(
          {
            detail: {
              error: 'not_ready',
              message: 'not ready',
              readiness: {
                checks: [
                  check({ message: 'Slack did not answer', fix_text: 'Connect Slack again' }),
                  check({
                    code: 'connection_unknown',
                    message: 'Mail is not set up',
                    fix_text: 'Ask an admin to set up Mail',
                  }),
                ],
              },
            },
          },
          409,
        ),
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    for (const text of [
      'Slack did not answer',
      'Connect Slack again',
      'Mail is not set up',
      'Ask an admin to set up Mail',
    ])
      expect(await within(dialog).findByText(text)).toBeInTheDocument()
  })

  it('draws the selected definition everywhere and hints at a newer version', async () => {
    renderAt(
      PAGE,
      {
        [`GET /api/workflows/${WF_ID}`]: async (req) => {
          const shown = (await OLD_FIRST(req).json()) as Record<string, unknown>
          return json({ ...shown, can_manage: false })
        },
      },
      READER,
    )
    expect(await screen.findByText('Old goal')).toBeInTheDocument()
    expect(screen.getByText('Version 2 is newer than the active version.')).toBeInTheDocument()
    expect(screen.queryByText(/Every real problem raised/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show version 2' }))
    expect(await screen.findByText(/Every real problem raised/)).toBeInTheDocument()
    expect(screen.queryByText('Old goal')).not.toBeInTheDocument()
    expect((await screen.findByTestId('diagram')).textContent).toContain('Notify')
  })

  it('tells the owner to review again when the active version changes under the open dialog', async () => {
    let baseline = 'a-1'
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({ ...READINESS_RED, current_activation_id: baseline }),
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    expect(within(dialog).queryByText('The active version changed; review again')).toBeNull()
    baseline = 'a-9'
    focusManager.setFocused(false)
    focusManager.setFocused(true)
    expect(
      await within(dialog).findByText('The active version changed; review again'),
    ).toBeInTheDocument()
    expect(within(dialog).getByRole('checkbox')).not.toBeChecked()
  })

  it('asks the server for the newest run of an older shown version and draws that one', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/runs`]: (req) =>
        new URL(req.url).searchParams.get('definition_version') === '1'
          ? json({ data: [{ ...RUN_LIVE, id: 'run-new', definition_version: 1 }] })
          : json({ data: [{ ...RUN_TEST, id: 'run-old', definition_version: 2 }] }),
    })
    await screen.findByTestId('diagram')
    await waitFor(() =>
      expect(requestsTo('GET', '/api/workflow-runs/run-new').length).toBeGreaterThan(0),
    )
    expect(requestsTo('GET', '/api/workflow-runs/run-old')).toHaveLength(0)
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/runs`).map((r) => new URL(r.url))
    expect(
      asked.some(
        (url) =>
          url.searchParams.get('definition_version') === '1' &&
          url.searchParams.get('limit') === '1',
      ),
    ).toBe(true)
  })

  it('recovers from a refused activation when the check is repeated', async () => {
    let refusedBlocker = true
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: (req) =>
        json(
          new URL(req.url).searchParams.get('probe') === 'true' && !refusedBlocker
            ? { ...READINESS_RED, blocking_count: 0, probe_scope: 'live' }
            : READINESS_RED,
        ),
      [`POST /api/workflows/${WF_ID}/activation`]: () =>
        json(
          {
            detail: {
              error: 'not_ready',
              message: 'not ready',
              readiness: { checks: [check({ message: 'Slack did not answer' })] },
            },
          },
          409,
        ),
    })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    expect(await within(dialog).findByText('Slack did not answer')).toBeInTheDocument()
    expect(confirm).toBeDisabled()
    refusedBlocker = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(within(dialog).queryByText('Slack did not answer')).toBeNull())
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('probe') === 'true')).toBe(true)
    await waitFor(() => expect(confirm).toBeEnabled())
  })

  const refusal = () =>
    json(
      {
        detail: {
          error: 'not_ready',
          message: 'not ready',
          readiness: { checks: [check({ message: 'Slack did not answer' })] },
        },
      },
      409,
    )

  async function refuseOnce() {
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Support Desk comments reach #support-alerts')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm).toBeEnabled())
    fireEvent.click(confirm)
    await within(dialog).findByText('Slack did not answer')
    return { dialog, confirm }
  }

  it('keeps confirmation off and the retry visible while the repeated live check fails', async () => {
    let probeDown = true
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: (req) =>
        new URL(req.url).searchParams.get('probe') === 'true'
          ? probeDown
            ? json({ detail: 'down' }, 500)
            : json({ ...READINESS_RED, blocking_count: 0, probe_scope: 'live' })
          : json(READINESS_RED),
      [`POST /api/workflows/${WF_ID}/activation`]: refusal,
    })
    const { dialog, confirm } = await refuseOnce()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Check again' })).toBeEnabled(),
    )
    expect(confirm).toBeDisabled()
    expect(within(dialog).getByText('Slack did not answer')).toBeInTheDocument()
    probeDown = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(confirm).toBeEnabled())
    expect(within(dialog).queryByText('Slack did not answer')).toBeNull()
  })

  it('keeps confirmation off after a failed live check even when no activation was refused', async () => {
    let fixed = false
    let probeDown = true
    renderAt(`${PAGE}?activate=2`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: (req) => {
        if (new URL(req.url).searchParams.get('probe') === 'true')
          return probeDown
            ? json({ detail: 'down' }, 500)
            : json({ ...READINESS_RED, probe_scope: 'live' })
        return fixed
          ? json(READINESS_RED)
          : json({
              ...READINESS_RED,
              blocking_count: 1,
              checks: [check({ message: 'Slack is not set up' })],
            })
      },
    })
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Slack is not set up')
    fixed = true
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(within(dialog).queryByText('Slack is not set up')).toBeNull())
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Check again' })).toBeEnabled(),
    )
    fireEvent.click(within(dialog).getByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    const confirm = within(dialog).getByRole('button', { name: 'Activate version 2' })
    expect(confirm).toBeDisabled()
    probeDown = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(confirm).toBeEnabled())
  })

  it('does not let an unrelated local refresh clear a refusal', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    let held = false
    let answered = 0
    renderAt(PAGE, {
      [`POST /api/workflows/${WF_ID}/activation`]: refusal,
      [`GET /api/workflows/${WF_ID}/readiness`]: async () => {
        if (held) {
          await gate
          answered += 1
        }
        return json(READINESS_RED)
      },
    })
    const { dialog, confirm } = await refuseOnce()
    held = true
    focusManager.setFocused(false)
    focusManager.setFocused(true)
    release()
    await waitFor(() => expect(answered).toBeGreaterThan(0))
    await act(async () => {})
    expect(within(dialog).getByText('Slack did not answer')).toBeInTheDocument()
    expect(confirm).toBeDisabled()
  })

  it('lets a successful live recheck stand in for a failed local refresh', async () => {
    let localDown = false
    renderAt(`${PAGE}?activate=2`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: (req) => {
        if (new URL(req.url).searchParams.get('probe') === 'true') return json(READINESS_RED)
        return localDown
          ? json({ detail: 'down' }, 500)
          : json({
              ...READINESS_RED,
              blocking_count: 1,
              checks: [check({ message: 'Slack is not set up' })],
            })
      },
    })
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByText('Slack is not set up')
    localDown = true
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    fireEvent.click(await within(dialog).findByRole('checkbox'))
    fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Go' } })
    await waitFor(() =>
      expect(within(dialog).getByRole('button', { name: 'Activate version 2' })).toBeEnabled(),
    )
  })

  it('keeps the run picker within six options when an older run is shown', async () => {
    const runs = Array.from({ length: 8 }, (_, i) => ({
      ...RUN_LIVE,
      id: `run-${i + 1}`,
      definition_version: 2,
      created_at: `2026-10-${String(28 - i).padStart(2, '0')}T08:00:00Z`,
    }))
    renderAt(`${PAGE}?run=run-8`, {
      [`GET /api/workflows/${WF_ID}`]: HEAD_ACTIVE,
      [`GET /api/workflows/${WF_ID}/runs`]: () => json({ data: runs }),
      [`GET /api/workflow-runs/run-8`]: () =>
        json({
          ...RUN_LIVE_DETAIL,
          run: runs[7],
          reduced: false,
          console: { definition_version: 2, definition: DEFINITION_V2, field_origins: {} },
        }),
    })
    const user = userEvent.setup()
    await waitFor(() =>
      expect(requestsTo('GET', '/api/workflow-runs/run-8').length).toBeGreaterThan(0),
    )
    await user.click(await screen.findByLabelText('Run shown'))
    expect(await screen.findAllByRole('option')).toHaveLength(6)
  })

  it('keeps a manually picked run when the tab switches to that run’s version', async () => {
    const detail = (id: string) =>
      json({
        ...RUN_LIVE_DETAIL,
        run: { ...RUN_LIVE, id },
        reduced: false,
        console: { definition_version: 2, definition: DEFINITION_V2, field_origins: {} },
      })
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/runs`]: (req) => {
        const wanted = new URL(req.url).searchParams.get('definition_version')
        const r2 = {
          ...RUN_LIVE,
          id: 'run-r2',
          definition_version: 2,
          created_at: '2026-10-28T08:00:00Z',
        }
        const r1 = {
          ...RUN_TEST,
          id: 'run-r1',
          definition_version: 2,
          created_at: '2026-10-27T08:00:00Z',
        }
        if (wanted === '2') return json({ data: [r2] })
        if (wanted === '1') return json({ data: [] })
        return json({ data: [r2, r1] })
      },
      [`GET /api/workflow-runs/run-r1`]: () => detail('run-r1'),
    })
    const user = userEvent.setup()
    await user.click(await screen.findByLabelText('Run shown'))
    const options = await screen.findAllByRole('option')
    await user.click(options[2]!)
    await user.click(await screen.findByRole('button', { name: 'Show version 2' }))
    await screen.findByText('Version 2, the version this run used')
    await waitFor(() =>
      expect(requestsTo('GET', '/api/workflow-runs/run-r1').length).toBeGreaterThan(0),
    )
    expect(requestsTo('GET', '/api/workflow-runs/run-r2')).toHaveLength(0)
  })

  it('keeps the selector and offers the newer version after a save while another was picked', async () => {
    const state = { head: 2 }
    const saved = (version: number) => ({
      version_number: version,
      digest: `sha256:${version}`,
      created_by: OWNER.id,
      created_at: '2026-10-20T09:00:00Z',
      contract_drift: [],
    })
    const shown = (req: Request) => {
      const asked = Number(new URL(req.url).searchParams.get('version')) || state.head
      return json({
        ...SHOW,
        versions: Array.from({ length: state.head }, (_, i) => saved(state.head - i)),
        version: {
          ...saved(asked),
          definition: {
            workflow: 'support-watch',
            goal: `Goal of version ${asked}`,
            do: [{ read: { agent: 'a', task: 'Task' } }],
          },
        },
      })
    }
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}`]: shown })
    expect(await screen.findByText('Goal of version 1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit the newest version' }))
    expect(await screen.findByText('Goal of version 2')).toBeInTheDocument()
    state.head = 3
    focusManager.setFocused(false)
    focusManager.setFocused(true)
    expect(
      await screen.findByText(/Changes start from the newest version, version 3\./),
    ).toBeInTheDocument()
    expect(await screen.findByText('Goal of version 1')).toBeInTheDocument()
    expect(screen.getByText('Definition shown')).toBeInTheDocument()
  })

  it('keeps the selector and a retry when the chosen definition cannot be loaded', async () => {
    let broken = true
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: (req) =>
        new URL(req.url).searchParams.get('version') === '1' && broken
          ? json({ detail: 'down' }, 500)
          : json(SHOW),
    })
    expect(await screen.findByText('Definition shown')).toBeInTheDocument()
    broken = false
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull())
  })

  it('opens both the activation and the designer from one link, and consumes both', async () => {
    const rendered = renderAt(`${PAGE}?designer=1&activate=2`)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Activate version 2?')).toBeInTheDocument()
    await waitFor(() => expect(rendered.router.state.location.searchStr).toBe(''))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByRole('dialog', { name: 'Designer' })).toBeInTheDocument()
  })

  it('says when a run of another version is drawn and drops the run when the version is switched', async () => {
    const rendered = renderAt(`${PAGE}?run=run-live`, {
      [`GET /api/workflow-runs/run-live`]: () =>
        json({
          ...RUN_LIVE_DETAIL,
          reduced: false,
          console: { definition_version: 2, definition: DEFINITION_V2, field_origins: {} },
        }),
    })
    await screen.findByRole('button', { name: 'Show version 2' })
    fireEvent.click(screen.getByRole('button', { name: 'Edit the newest version' }))
    await waitFor(() => expect(rendered.router.state.location.searchStr).not.toContain('run='))
  })

  it('does not show a ready banner above a failed re-check', async () => {
    let down = false
    renderAt(`${PAGE}?tab=readiness`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        down ? json({ detail: 'down' }, 500) : json(READINESS_RED),
    })
    expect(await screen.findByText('Ready to activate')).toBeInTheDocument()
    down = true
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(screen.queryByText('Ready to activate')).toBeNull())
  })

  it('heads the readiness tab by the readiness state', async () => {
    renderAt(`${PAGE}?tab=readiness`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () =>
        json({
          ...READINESS_RED,
          readiness_state: 'active_ok',
          to_confirm_count: 0,
          blocking_count: 0,
        }),
    })
    const scope = await screen.findByText(/connections were not checked live/)
    const banner = scope.closest<HTMLElement>('.note')!
    expect(within(banner).getByText('Active')).toBeInTheDocument()
    expect(screen.queryByText('Ready to activate')).toBeNull()
  })

  it('keeps a plain diagram when the runs cannot be loaded', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: HEAD_ACTIVE,
      [`GET /api/workflows/${WF_ID}/runs`]: () => json({ detail: 'down' }, 500),
    })
    expect((await screen.findByTestId('diagram')).textContent).toContain('Notify')
    expect(screen.queryByText('Run shown')).not.toBeInTheDocument()
  })

  it('gives a reader no controls and says why readiness is hidden', async () => {
    renderAt(
      `${PAGE}?tab=readiness`,
      {
        [`GET /api/workflows/${WF_ID}/readiness`]: FORBIDDEN,
        [`GET /api/workflows/${WF_ID}/consents`]: FORBIDDEN,
      },
      { id: 'u-reader', email: 'reader@example.com' },
    )
    expect(await screen.findByText(/Only the owner and the owner’s deputies/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Activate version/ })).toBeNull()
  })

  it('lets the person a workflow asks lend their connection and then withdraw it', async () => {
    let lent = false
    const own = { ...CONSENT, person_user_id: LENDER_ID, connection_ref: 'slack' }
    renderAt(
      `${PAGE}?tab=settings`,
      {
        [`GET /api/workflows/${WF_ID}/consents`]: () => json({ data: lent ? [own] : [] }),
        [`POST /api/workflows/${WF_ID}/consents`]: () => {
          lent = true
          return json(own, 201)
        },
        [`DELETE /api/workflows/${WF_ID}/consents/${own.id}`]: () => {
          lent = false
          return new Response(null, { status: 204 })
        },
      },
      { id: LENDER_ID, email: 'lender@example.com' },
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Lend it…' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lend connection' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/consents`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/consents`)).toEqual({
      connection: 'Slack',
      operations: ['slack.post_message'],
      succession_allowed: false,
    })
    expect(
      await screen.findByRole('button', { name: /Withdraw the consent of You/ }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Lend it…' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Withdraw the consent of You/ }))
    const confirm = await screen.findByRole('dialog')
    fireEvent.click(within(confirm).getByRole('button', { name: 'Withdraw' }))
    expect(await screen.findByRole('button', { name: 'Lend it…' })).toBeInTheDocument()
  })

  it('offers activation again when the authority changed under the active version', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({
          ...SHOW,
          active_version: 2,
          active_authority_epoch: 1,
          authority_epoch: 2,
          needs_reactivation: true,
        }),
    })
    expect(
      await screen.findByRole('button', { name: 'Activate version 2 again' }),
    ).toBeInTheDocument()
  })

  it('gives an admin the operator controls of an instance workflow the server allows', async () => {
    const instance = (operations: string[]) => () =>
      json({ ...SHOW, owner_user_id: 'agnes', instance: true, instance_operations: operations })
    const admin = { id: 'u-admin', email: 'admin@example.com' }
    const { unmount } = renderAt(
      PAGE,
      {
        [`GET /api/workflows/${WF_ID}`]: instance([
          'activate',
          'deactivate',
          'pause',
          'resume',
          'start_run',
          'test_run',
          'save_version',
        ]),
      },
      admin,
    )
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    expect(screen.getByRole('button', { name: 'Run now' })).toBeInTheDocument()
    unmount()
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}`]: instance(['pause', 'deactivate']) }, admin)
    expect(await screen.findByText('Support watch')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Activate version/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Run now' })).toBeNull()
  })

  it('does not let an admin grant a job that still runs on its own schedule', async () => {
    const user = userEvent.setup()
    const job = (name: string, schedule: string, words: string) => ({
      name,
      command: `python ${name}.py`,
      schedule,
      schedule_words: words,
      timeout_s: 600,
      defined_at: '2026-11-01T09:00:00Z',
    })
    renderAt(
      `${PAGE}?tab=settings`,
      {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({
            ...SHOW,
            owner_user_id: 'agnes',
            instance: true,
            instance_operations: ['grant_job'],
            version: {
              ...SHOW.version,
              definition: {
                do: [{ sync: { call: 'app.run_job', input: { app: 'iwf-test', job: 'nightly' } } }],
              },
            },
          }),
        'GET /api/data-apps': () =>
          json([
            {
              slug: 'iwf-test',
              name: 'IWF test',
              repo_mode: 'git',
              data_identity: 'service_account',
              service_account: { id: 'sa-1', name: 'iwf-test', active: true },
            },
          ]),
        'GET /api/data-apps/iwf-test/jobs': () =>
          json({
            data: [
              job('ping', 'manual', 'Run by hand only'),
              job('nightly', 'daily 05:00', 'Every day at 05:00 UTC'),
            ],
            has_more: false,
            enabled: true,
          }),
      },
      { id: 'u-admin', email: 'admin@example.com' },
    )
    await user.click(await screen.findByRole('button', { name: 'Grant job…' }))
    const dialog = await screen.findByRole('dialog')
    const picker = await within(dialog).findByRole('combobox', { name: /^Job/ })
    await waitFor(() => expect(picker).toHaveTextContent('nightly'))
    const grant = () => within(dialog).getByRole('button', { name: 'Grant job' })
    expect(grant()).toHaveAttribute('aria-disabled', 'true')
    await user.click(picker)
    expect(await screen.findByRole('option', { name: /nightly/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.click(screen.getByRole('option', { name: /ping/ }))
    await waitFor(() => expect(picker).toHaveTextContent('ping'))
    expect(grant()).toHaveAttribute('aria-disabled', 'false')
  })

  it('shows a deputy only the status, the reduced readiness and the pause controls', async () => {
    renderAt(
      PAGE,
      {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({
            ...SHOW,
            deputy_view: true,
            versions: [],
            version: null,
            paused: { at: '2026-10-20T09:00:00Z', reason: 'owner_request' },
          }),
        [`GET /api/workflows/${WF_ID}/readiness`]: () =>
          json({
            artifact_id: WF_ID,
            version_number: 1,
            digest: null,
            ready: false,
            authority_epoch: 1,
            checks: [
              {
                code: 'agent_missing',
                status: 'red',
                kind: 'local',
                message: '',
                path: '',
                subject: null,
              },
            ],
            disclosure: { acknowledgements_required: [], blocked: [] },
            duration_ms: 3,
            probed_connections: 0,
          }),
        [`POST /api/workflows/${WF_ID}/resume`]: () =>
          json({ paused: false, changed: true, by: 'deputy' }),
      },
      { id: 'u-dep', email: 'dana@example.com' },
    )
    expect(await screen.findByText('Agent missing')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Definition' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Check connections' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Activate version/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/resume`)).toHaveLength(1),
    )
  })
})
