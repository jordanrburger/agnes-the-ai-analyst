import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../api/errors'
import { handBackProblem, handBackStart } from '../DefinitionEditor'
import { DEFINITION_V2, SHOW, WF_ID } from '../testing/fixtures'
import { json, renderAt, requestsTo, stubFetch, type Handler } from '../testing/harness'

vi.mock('../../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({
    nodes,
    onOpen,
  }: {
    nodes: { id: string; title: string; openable?: boolean }[]
    onOpen: (id: string) => void
  }) => (
    <ul>
      {nodes.map((node) =>
        node.openable ? (
          <li key={node.id}>
            <button type="button" onClick={() => onOpen(node.id)}>
              {`Open ${node.id}`}
            </button>
          </li>
        ) : null,
      )}
    </ul>
  ),
}))

stubFetch()

afterEach(() => vi.restoreAllMocks())

const PREVIEW = `/api/workflows/${WF_ID}/edits/preview`
const WORKING = { ...DEFINITION_V2, goal: 'Tell finance every morning' }
const WORKING_YAML = 'workflow: support-watch\ngoal: Tell finance every morning\n'
const CLEAN: Handler = () =>
  json({ valid: true, errors: [], warnings: [], contracts: {}, nested: [] })
const CATALOGUE = {
  workflow: {
    fields: [{ key: 'goal', label: 'Goal', help: 'The one sentence.', control: 'text' }],
    structure: [],
    yaml_only: [],
  },
  kinds: {},
  insertable: [],
}

function previewOf(yaml: string) {
  return {
    base_version: 2,
    head_version: 2,
    definition: WORKING,
    valid: true,
    errors: [],
    warnings: [],
    yaml,
    changes: { steps: [], other: ['goal'] },
    ops: [],
    scope: {},
  }
}

async function previewBodies(): Promise<Record<string, unknown>[]> {
  return Promise.all(
    requestsTo('POST', PREVIEW).map(async (req) => JSON.parse(await req.clone().text())),
  )
}

async function editAsYaml(diagramYaml: string, validate: Handler) {
  renderAt(`/workflows/${WF_ID}?tab=diagram`, {
    [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, active_version: 2 }),
    'GET /api/workflows/dsl': () => json({ contracts: [], editor: CATALOGUE }),
    'POST /api/workflows/validate': validate,
    [`POST ${PREVIEW}`]: async (req) => {
      const body = (await req.json()) as { yaml?: string }
      return json(previewOf(body.yaml ?? diagramYaml))
    },
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Open n:~trigger' }))
  const panel = await screen.findByRole('dialog', { name: 'Workflow' })
  await userEvent.type(await within(panel).findByRole('textbox', { name: /Goal/ }), '!')
  await screen.findByText('Changes to version 2')
  fireEvent.click(await screen.findByRole('button', { name: 'Edit as YAML' }))
  await screen.findByText('Edit the definition')
}

describe('Edit as YAML and back', () => {
  it('hands the unsaved changes to the YAML editor and back, one copy at a time', async () => {
    await editAsYaml(WORKING_YAML, CLEAN)
    expect(screen.queryByText('Changes to version 2')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Edit in the diagram' }))
    await screen.findByText('Changes to version 2')
    expect(screen.queryByText('Edit the definition')).toBeNull()
    const bodies = await previewBodies()
    expect(bodies.find((body) => 'yaml' in body)).toEqual({
      base_version: 2,
      yaml: WORKING_YAML,
      ops: [],
    })
    await waitFor(async () =>
      expect((await previewBodies()).at(-1)).toMatchObject({
        base_version: 2,
        ops: [],
        definition: WORKING,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByText('Discard your unsaved changes?')).toBeTruthy()
  })

  it('keeps text that does not read as YAML in the YAML editor and says which line to fix', async () => {
    const unreadable = () =>
      json(
        {
          detail: {
            error: 'invalid_content',
            message:
              'not valid YAML: while parsing a flow sequence\n  in "<unicode string>", line 2, column 7\nexpected \',\' or \']\'\n  in "<unicode string>", line 3, column 1',
          },
        },
        400,
      )
    await editAsYaml('workflow: support-watch\ngoal: [unclosed\n', unreadable)
    const back = () => screen.getByRole('button', { name: 'Edit in the diagram' })
    await waitFor(() => expect(back()).toHaveAttribute('aria-disabled', 'true'))
    expect(await screen.findByText(/Line 3, column 1 is not valid YAML/)).toBeTruthy()
    const sent = requestsTo('POST', PREVIEW).length
    fireEvent.click(back())
    expect(requestsTo('POST', PREVIEW)).toHaveLength(sent)
    expect(screen.getByText('Edit the definition')).toBeTruthy()
  })

  it('starts the diagram from the text only when the text changed, and names the line it cannot read', () => {
    const base = { version: 7, yaml: 'goal: a\n', label: 7 }
    expect(handBackStart(base, 'goal: a\n', { definition: { goal: 'a' } })).toEqual({
      head: 7,
      from: 7,
    })
    expect(handBackStart(base, 'goal: b\n', { definition: { goal: 'b' } })).toEqual({
      head: 7,
      from: 7,
      definition: { goal: 'b' },
      edited: true,
    })
    const error = new ApiError('Bad request', 400, [], {
      error: 'invalid_content',
      message:
        'not valid YAML: mapping values are not allowed here\n  in "<unicode string>", line 4, column 9',
    })
    expect(handBackProblem(error, 'goal: a: b\n')).toBe(
      'The diagram cannot read this text yet. Line 4, column 9 is not valid YAML (mapping values are not allowed here). Check the indentation, colons and quotes there.',
    )
  })
})
