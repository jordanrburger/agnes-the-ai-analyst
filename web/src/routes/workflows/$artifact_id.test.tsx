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
const addNote = (dialog: HTMLElement, value: string) => {
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add a note to this activation' }))
  fireEvent.change(within(dialog).getByRole('textbox'), { target: { value } })
}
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
    expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Diagram step Read' }))
    const panel = await screen.findByRole('dialog', { name: 'Read' })
    const task = await within(panel).findByRole('textbox', { name: /Task/ })
    expect(task).toHaveValue('Read the new comments and mark the real problems')
    await userEvent.type(task, '!')
    expect(await screen.findByText('Changes to version 2')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save as a new version' })).toBeInTheDocument()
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

  it('saves the changes as a new version, goes back to the plain diagram header and opens its activation', async () => {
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
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save and activate' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/versions`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/versions`)).toMatchObject({
      base_version: 2,
    })
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Save as a new version' })).toBeNull(),
    )
    await waitFor(() => expect(screen.queryByText('Changes to version 2')).toBeNull())
    expect(screen.queryByRole('button', { name: 'Save as a new version' })).toBeNull()
    expect(await screen.findByRole('dialog', { name: 'Activate version 3?' })).toBeInTheDocument()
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
      screen.getByText('Only the owner and the workflow’s Editors change it.'),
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
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'no')
    expect(
      screen.getByText(/Changes start from the newest version, version 2\./),
    ).toBeInTheDocument()
    expect(screen.queryByText('Version 2 is newer than the active version.')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Edit the newest version' }))
    await waitFor(() =>
      expect(screen.getByTestId('diagram')).toHaveAttribute('data-editable', 'yes'),
    )
    expect(screen.queryByRole('button', { name: 'Edit the newest version' })).toBeNull()
  })

  it('opens the newest version with no run, and draws a run only when the link names one', async () => {
    const runHandlers = {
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
    }
    renderAt(PAGE, runHandlers)
    expect(await screen.findByTestId('diagram')).toHaveAttribute('data-editable', 'yes')
    expect(screen.queryByLabelText('Run shown')).toBeNull()
    expect(requestsTo('GET', '/api/workflow-runs/run-new')).toHaveLength(0)
  })

  it('shows the run a link names, says so in the page note and goes back to the diagram', async () => {
    const rendered = renderAt(`${PAGE}?run=run-new`, {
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
    })
    expect(await screen.findByText(/Showing the run of/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('diagram')).toHaveAttribute('data-editable', 'no'),
    )
    expect(screen.getByText(/A run is shown; go back to the diagram/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back to the diagram' }))
    await waitFor(() => expect(rendered.router.state.location.searchStr).not.toContain('run='))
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

  it('says the open runs could not be checked and keeps the rest of the dialog', async () => {
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}/runs`]: () => json({ detail: 'down' }, 500) })
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    expect(
      await within(dialog).findByText(/Could not check which runs are still open/),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText('What changes compared with the active version 1'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/Open runs of version/)).not.toBeInTheDocument()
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
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    await within(dialog).findByRole('checkbox')
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    expect(
      within(dialog).getByText('What changes compared with the active version 1'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('Changed step: Notify')).toBeInTheDocument()
    expect(
      await within(dialog).findByText(/Open runs of version 1 will end: 2 runs/),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText(
        'This version will run with your rights: 4 steps, every 3 hours (counted from activation) and when you press Run now. A later version has to be activated again.',
      ),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/webhook/)).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/will no longer start runs/)).not.toBeInTheDocument()
    expect(within(dialog).getByRole('region', { name: 'Where data goes' })).toBeInTheDocument()
    expect(within(dialog).getByText('Support Desk')).toBeInTheDocument()
    expect(within(dialog).getByText('#support-alerts')).toBeInTheDocument()
    expect(
      within(dialog).getByText('Anyone who can read this channel could see that data.'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText('Why are you activating it? (optional)')).toBeNull()
    addNote(dialog, '  Ship it  ')
    expect(within(dialog).getByText('Why are you activating it? (optional)')).toBeInTheDocument()
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'I understand that data from this Linear project may appear in this Slack channel.',
      }),
    )
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('version') === '2')).toBe(true)
    fireEvent.click(confirm())
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/activation`)).toEqual({
      version: 2,
      acknowledged: ['ack-1'],
      note: 'Ship it',
      expected_active_activation_id: 'a-1',
    })
  })

  const TWO_PAGES = (reusable: string[]) => ({
    ...READINESS_RED,
    reusable_acknowledgements: reusable,
    disclosure: {
      acknowledgements_required: [],
      blocked: [],
      acknowledgements: [
        {
          acknowledgement_id: 'ack-brief',
          pair_ids: ['pair-a', 'pair-b'],
          destination: { kind: 'artifact', value: 'art-brief' },
          destination_title: 'Weekly CFO brief',
          destination_sharing: { level: 'groups', groups: ['Finance'], people: 0 },
          sources: [
            { kind: 'agnes_table', value: 'tbl_margin', label: 'ax_margin_monthly' },
            { kind: 'agnes_table', value: 'tbl_freight', label: 'ax_freight_costs' },
          ],
          text: 'Data from the tables … may be shared in the artifact “Weekly CFO brief”.',
        },
        {
          acknowledgement_id: 'ack-staged',
          pair_ids: ['pair-c'],
          destination: { kind: 'artifact', value: 'art-staged' },
          destination_title: 'Staged list prices',
          destination_sharing: { level: 'private' },
          sources: [{ kind: 'agnes_table', value: 'tbl_margin', label: 'ax_margin_monthly' }],
          text: 'Data from the table … may be shared in the artifact “Staged list prices”.',
        },
      ],
    },
  })

  async function openActivation() {
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('checkbox')
    return dialog
  }

  it('confirms every place with one checkbox after naming the sources and who can open each artifact', async () => {
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () => json(TWO_PAGES([])),
      [`POST /api/workflows/${WF_ID}/activation`]: () =>
        json({ id: 'a-2', artifact_id: WF_ID, version_number: 2, acknowledgements: [] }),
    })
    const dialog = await openActivation()
    expect(within(dialog).getAllByRole('checkbox')).toHaveLength(1)
    expect(within(dialog).getByText('2 tables')).toBeInTheDocument()
    expect(within(dialog).getAllByText('ax_margin_monthly')).toHaveLength(1)
    expect(within(dialog).getByText('Weekly CFO brief')).toBeInTheDocument()
    expect(within(dialog).getByText('Finance')).toBeInTheDocument()
    expect(within(dialog).getByText('Private')).toBeInTheDocument()
    expect(
      within(dialog).getByText('Anyone who can open these artifacts could read that data.'),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/tbl_margin|art-brief/)).toBeNull()
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Which tables reach which artifact' }),
    )
    expect(within(dialog).getAllByText('ax_margin_monthly')).toHaveLength(3)
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'I understand that data from these tables may appear in these artifacts.',
      }),
    )
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.click(confirm())
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/activation`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/activation`)).toMatchObject({
      acknowledged: ['ack-brief', 'ack-staged'],
    })
  })

  it('keeps the box ticked only when every place was confirmed at the active version', async () => {
    let reusable = ['ack-brief', 'ack-staged']
    renderAt(PAGE, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () => json(TWO_PAGES(reusable)),
    })
    let dialog = await openActivation()
    expect(within(dialog).getByRole('checkbox')).toBeChecked()
    expect(
      within(dialog).getByText('You confirmed this when version 1 was activated.'),
    ).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    reusable = ['ack-brief']
    dialog = await openActivation()
    await waitFor(() =>
      expect(
        within(dialog).getByText('New since version 1 was activated: Staged list prices.'),
      ).toBeInTheDocument(),
    )
    expect(within(dialog).getByRole('checkbox')).not.toBeChecked()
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
    await within(dialog).findByRole('checkbox')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    addNote(dialog, 'Back to the stable one')
    const confirm = () => within(dialog).getByRole('button', { name: 'Return to version 1' })
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.click(confirm())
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
    addNote(dialog, 'Back')
    expect(within(dialog).getByRole('button', { name: 'Return to version 1' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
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
    expect(
      within(dialog).getByRole('button', { name: 'Add a note to this activation' }),
    ).toBeEnabled()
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
          await within(dialog).findByText(/Open runs of version 2 will end: 2 runs/),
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
    addNote(dialog, 'Go')
    expect(within(dialog).getByRole('button', { name: 'Activate version 2' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('counts the note in characters, not UTF-16 units', async () => {
    renderAt(PAGE)
    const activateButton = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(activateButton).toBeEnabled())
    fireEvent.click(activateButton)
    const dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('checkbox')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    addNote(dialog, '😀'.repeat(500))
    const note = within(dialog).getByRole('textbox')
    expect(note).toHaveFocus()
    expect(within(dialog).getByText('500 / 500')).toBeInTheDocument()
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.change(note, { target: { value: '😀'.repeat(501) } })
    await waitFor(() => expect(confirm()).toHaveAttribute('aria-disabled', 'true'))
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
    expect(await screen.findByText('no connection named slack is set up')).toBeInTheDocument()
  })

  it('says the readiness check failed and offers to check again', async () => {
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}/readiness`]: () => json({ detail: 'x' }, 500) })
    const button = await screen.findByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(button).toBeDisabled())
    await userEvent.click(screen.getByRole('button', { name: /More actions for/ }))
    expect(
      await screen.findByRole('menuitem', { name: 'Check readiness again' }),
    ).toBeInTheDocument()
  })

  it('does not call a confirmation-only report blocked', async () => {
    renderAt(`${PAGE}?tab=readiness`)
    expect(await screen.findByText(/Confirm 1 disclosure when activating\./)).toBeInTheDocument()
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
    expect(screen.getAllByText('Ask an admin to grant the tool').length).toBeGreaterThan(0)
    const fixes = screen.getAllByRole('link', { name: 'Fix this' })
    expect(fixes.every((fix) => fix.getAttribute('href') === '/admin/mcp-tools/t1/grants')).toBe(
      true,
    )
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
    await within(dialog).findByRole('checkbox')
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
    await within(dialog).findByRole('checkbox')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    addNote(dialog, 'Go')
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.click(confirm())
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
    expect(
      await screen.findByText('Version 2 is newer than the active version.'),
    ).toBeInTheDocument()
    expect((await screen.findByTestId('diagram')).textContent).not.toContain('Notify')
    fireEvent.click(screen.getByRole('button', { name: 'Show version 2' }))
    await waitFor(() => expect(screen.getByTestId('diagram').textContent).toContain('Notify'))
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
    await within(dialog).findByRole('checkbox')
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
    await within(dialog).findByRole('checkbox')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    addNote(dialog, 'Go')
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.click(confirm())
    expect(await within(dialog).findByText('Slack did not answer')).toBeInTheDocument()
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    refusedBlocker = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(within(dialog).queryByText('Slack did not answer')).toBeNull())
    const asked = requestsTo('GET', `/api/workflows/${WF_ID}/readiness`).map((r) => new URL(r.url))
    expect(asked.some((url) => url.searchParams.get('probe') === 'true')).toBe(true)
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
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
    await within(dialog).findByRole('checkbox')
    fireEvent.click(within(dialog).getByRole('checkbox'))
    addNote(dialog, 'Go')
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
    fireEvent.click(confirm())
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
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    expect(within(dialog).getByText('Slack did not answer')).toBeInTheDocument()
    probeDown = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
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
    addNote(dialog, 'Go')
    const confirm = () => within(dialog).getByRole('button', { name: 'Activate version 2' })
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
    probeDown = false
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(confirm()).not.toHaveAttribute('aria-disabled', 'true'))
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
    expect(confirm()).toHaveAttribute('aria-disabled', 'true')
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
    addNote(dialog, 'Go')
    await waitFor(() =>
      expect(
        within(dialog).getByRole('button', { name: 'Activate version 2' }),
      ).not.toHaveAttribute('aria-disabled', 'true'),
    )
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
            do: [{ read: { agent: 'a', task: 'Task', title: `Goal of version ${asked}` } }],
          },
        },
      })
    }
    renderAt(PAGE, { [`GET /api/workflows/${WF_ID}`]: shown })
    expect(await screen.findByText('Goal of version 1')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Edit the newest version' }))
    expect((await screen.findAllByText('Goal of version 2')).length).toBeGreaterThan(0)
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
    expect(await screen.findByText(/Ready to activate:/)).toBeInTheDocument()
    down = true
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    await waitFor(() => expect(screen.queryByText(/Ready to activate:/)).toBeNull())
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
    expect(await screen.findByText(/Connections were not asked/)).toBeInTheDocument()
    expect(screen.getByText(/Ready: .* pass for version 2/)).toBeInTheDocument()
    expect(screen.queryByText(/Ready to activate:/)).toBeNull()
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

  it('renders the description as Markdown in About and its first paragraph in the header', async () => {
    const description = '## Desk watch\n\nChecks the **desk**:\n\n- reads comments\n- posts alerts'
    const markdownShow = {
      ...SHOW,
      version: { ...SHOW.version!, definition: { ...DEFINITION_V2, goal: '', description } },
    }
    renderAt(`${PAGE}?tab=settings`, {
      [`GET /api/workflows/${WF_ID}`]: () => json(markdownShow),
    })
    expect(await screen.findByText('reads comments')).toBeInTheDocument()
    const about = document.getElementById('workflow-about') as HTMLElement
    expect(within(about).getAllByRole('listitem')).toHaveLength(2)
    expect(within(about).queryByText(/\*\*desk\*\*/)).toBeNull()
    const header = document.querySelector('.page-header') as HTMLElement
    expect(within(header).getByText('Desk watch')).toBeInTheDocument()
    expect(within(header).queryByText(/reads comments/)).toBeNull()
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

  it('opens a service workflow under the admin area and a person’s workflow under Workflows', async () => {
    const admin = { id: 'u-admin', email: 'admin@example.com', isAdmin: true }
    const service = () => json({ ...SHOW, owner_user_id: 'agnes', instance: true })
    const { router, unmount } = renderAt(
      `${PAGE}?tab=runs`,
      { [`GET /api/workflows/${WF_ID}`]: service },
      admin,
    )
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/admin/service-workflows/${WF_ID}`),
    )
    expect(router.state.location.searchStr).toBe('?tab=runs')
    expect(await screen.findByRole('link', { name: /Service workflows/ })).toHaveAttribute(
      'href',
      '/admin/service-workflows',
    )
    unmount()
    const person = renderAt(`/admin/service-workflows/${WF_ID}`, {}, admin)
    await waitFor(() => expect(person.router.state.location.pathname).toBe(PAGE))
  })

  it('gives an admin the operator controls of a service workflow the server allows', async () => {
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
