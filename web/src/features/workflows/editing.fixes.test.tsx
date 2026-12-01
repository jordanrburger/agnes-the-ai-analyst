import userEvent from '@testing-library/user-event'
import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DEFINITION_V2, RUN_LIVE, RUN_LIVE_DETAIL, SHOW, WF_ID } from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({
    nodes,
    onOpen,
    insertMenu,
    selectedCard,
    legendSlot,
  }: {
    nodes: { id: string; title: string; openable?: boolean }[]
    onOpen: (id: string) => void
    insertMenu?: unknown
    selectedCard?: { label: string; render: () => React.ReactNode }
    legendSlot?: React.ReactNode
  }) => (
    <>
      <div data-testid="legend">{legendSlot}</div>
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
      {selectedCard ? (
        <div role="dialog" aria-label={selectedCard.label}>
          {selectedCard.render()}
        </div>
      ) : null}
    </>
  ),
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`
const PREVIEW = `/api/workflows/${WF_ID}/edits/preview`
const TASK = 'Read the new comments and mark the real problems'
const CATALOGUE = {
  workflow: { fields: [], structure: [], yaml_only: [] },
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
const PREVIEWS = async (req: Request) => {
  const body = (await req.json()) as { ops: { op: string; field?: string; value?: unknown }[] }
  const task = [...body.ops].reverse().find((op) => op.op === 'set' && op.field === 'task')?.value
  const [read, ...rest] = DEFINITION_V2.do
  return json({
    base_version: 2,
    head_version: 2,
    definition:
      task === undefined
        ? DEFINITION_V2
        : { ...DEFINITION_V2, do: [{ read: { ...read!.read, task } }, ...rest] },
    valid: true,
    errors: [],
    warnings: [],
    yaml: 'workflow: support-watch\n',
    changes: { steps: body.ops.length > 0 ? [{ name: 'read' }] : [], other: [] },
    ops: [],
    scope: {},
  })
}
const runOn = (version: number) => ({
  [`GET /api/workflows/${WF_ID}/runs`]: () =>
    json({ data: [{ ...RUN_LIVE, id: 'run-new', definition_version: version }] }),
  [`GET /api/workflow-runs/run-new`]: () =>
    json({
      ...RUN_LIVE_DETAIL,
      run: { ...RUN_LIVE, id: 'run-new', definition_version: version },
      reduced: false,
      console: { definition_version: version, definition: DEFINITION_V2, field_origins: {} },
    }),
  'GET /api/workflows/dsl': () => json({ contracts: [], editor: CATALOGUE }),
  [`POST ${PREVIEW}`]: PREVIEWS,
})

async function openStepSettings() {
  await userEvent.click(await screen.findByRole('button', { name: 'Diagram step Read' }))
  const card = await screen.findByRole('dialog', { name: /Read/ })
  await userEvent.click(within(card).getByRole('tab', { name: 'Step settings' }))
  return card
}

describe('Editing a step from a run card', () => {
  it('carries an unsaved change to Design without asking to leave', async () => {
    const { router } = renderAt(`${PAGE}?tab=runs&run=run-new`, {
      [`GET /api/workflows/${WF_ID}`]: () =>
        json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' }),
      ...runOn(2),
    })
    const card = await openStepSettings()
    const task = await within(card).findByRole('textbox', { name: /Task/ })
    await userEvent.type(task, ' now')
    await userEvent.click(within(card).getByRole('button', { name: 'Open in the full editor' }))
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ tab: 'diagram', step: 'read' }),
    )
    expect(screen.queryByText('Leave with unsaved changes?')).toBeNull()
    await waitFor(() =>
      expect(
        within(screen.getByRole('dialog', { name: /Read/ })).getByRole('textbox', { name: /Task/ }),
      ).toHaveValue(`${TASK} now`),
    )
  })

  it('lets the owner change the newest version from a run while an older one is active', async () => {
    renderAt(`${PAGE}?tab=runs&run=run-new`, {
      [`GET /api/workflows/${WF_ID}`]: (req) =>
        new URL(req.url).searchParams.get('version') === '1'
          ? json({ ...SHOW, version: { ...SHOW.version!, version_number: 1 } })
          : json(SHOW),
      ...runOn(1),
    })
    const card = await openStepSettings()
    expect(await within(card).findByRole('textbox', { name: /Task/ })).toBeInTheDocument()
    expect(
      within(card).getByRole('button', { name: 'Open in the full editor' }),
    ).toBeInTheDocument()
    expect(within(card).queryByText(/Changes start from the newest version/)).toBeNull()
  })
})
