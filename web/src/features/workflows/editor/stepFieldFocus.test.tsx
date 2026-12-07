import userEvent from '@testing-library/user-event'
import { act, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFINITION_V2, RUN_LIVE, RUN_LIVE_DETAIL, SHOW, WF_ID } from '../testing/fixtures'
import { json, renderAt, stubFetch } from '../testing/harness'

vi.mock('../../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({
    nodes,
    onOpen,
    selectedCard,
  }: {
    nodes: { id: string; title: string; openable?: boolean }[]
    onOpen: (id: string) => void
    selectedCard?: { label: string; render: () => React.ReactNode }
  }) => (
    <>
      <ul data-testid="diagram">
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
        <div role="dialog" aria-label="Open step">
          {selectedCard.render()}
        </div>
      ) : null}
    </>
  ),
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`
const PREVIEW = `/api/workflows/${WF_ID}/edits/preview`
const CATALOGUE = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {
    agent: {
      label: 'Agent',
      fields: [
        {
          key: 'title',
          label: 'Title',
          help: 'What people see.',
          control: 'text',
          required: false,
        },
        { key: 'task', label: 'Task', help: 'What the agent does.', control: 'multiline' },
      ],
      structure: [],
      yaml_only: [],
    },
  },
  insertable: [{ kind: 'agent', label: 'Agent' }],
}

const preview = async (req: Request) => {
  const body = (await req.json()) as { ops: { op: string; field?: string; value?: unknown }[] }
  const title = [...body.ops].reverse().find((op) => op.op === 'set' && op.field === 'title')?.value
  const [read, ...rest] = DEFINITION_V2.do
  return json({
    base_version: 2,
    head_version: 2,
    definition:
      title === undefined
        ? DEFINITION_V2
        : { ...DEFINITION_V2, do: [{ read: { ...read!.read, title } }, ...rest] },
    valid: true,
    errors: [],
    warnings: [],
    yaml: 'workflow: support-watch\n',
    changes: { steps: body.ops.length > 0 ? [{ name: 'read' }] : [], other: [] },
    ops: [],
    scope: {},
  })
}

const handlers = {
  [`GET /api/workflows/${WF_ID}`]: () =>
    json({ ...SHOW, active_version: 2, active_activation_id: 'a-2' }),
  [`GET /api/workflows/${WF_ID}/runs`]: () =>
    json({ data: [{ ...RUN_LIVE, id: 'run-new', definition_version: 2 }] }),
  [`GET /api/workflow-runs/run-new`]: () =>
    json({
      ...RUN_LIVE_DETAIL,
      run: { ...RUN_LIVE, id: 'run-new', definition_version: 2 },
      reduced: false,
      console: { definition_version: 2, definition: DEFINITION_V2, field_origins: {} },
    }),
  'GET /api/workflows/dsl': () => json({ contracts: [], editor: CATALOGUE }),
  [`POST ${PREVIEW}`]: preview,
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
})

afterEach(() => {
  vi.useRealTimers()
})

async function keepsFocus(user: ReturnType<typeof userEvent.setup>, card: HTMLElement) {
  const title = await within(card).findByRole('textbox', { name: /Title/ })
  await user.click(title)
  await user.type(title, 'Z')
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500)
  })
  const now = within(screen.getByRole('dialog', { name: 'Open step' })).getByRole('textbox', {
    name: /Title/,
  })
  expect(document.activeElement).toBe(now)
  await user.keyboard('Y')
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500)
  })
  expect(document.activeElement).toBe(
    within(screen.getByRole('dialog', { name: 'Open step' })).getByRole('textbox', {
      name: /Title/,
    }),
  )
  expect(document.activeElement).toHaveValue('ZY')
}

describe('a text field in a step card', () => {
  it('keeps focus on Design after the change is checked', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderAt(`${PAGE}?tab=diagram`, handlers)
    await user.click(await screen.findByRole('button', { name: 'Diagram step Read' }))
    await keepsFocus(user, await screen.findByRole('dialog', { name: 'Open step' }))
  })

  it('keeps focus in a run card’s Step settings after the change is checked', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderAt(`${PAGE}?tab=runs&run=run-new`, handlers)
    await user.click(await screen.findByRole('button', { name: 'Diagram step Read' }))
    const card = await screen.findByRole('dialog', { name: 'Open step' })
    await user.click(within(card).getByRole('tab', { name: 'Step settings' }))
    await keepsFocus(user, card)
  })
})
