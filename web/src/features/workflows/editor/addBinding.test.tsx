import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../../api/client'
import { useFormSections } from '../../../patterns/FormPage'
import type { EditPreview, EditorCatalogue } from '../types'
import { useBindingEditor } from './BindingsSection'
import { StepPanel } from './StepPanel'
import { useWorkflowEditor, type WorkflowEditor } from './useWorkflowEditor'

const CATALOGUE: EditorCatalogue = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {
    human: {
      label: 'Person step',
      fields: [
        {
          key: 'human',
          label: 'Person',
          help: 'Who answers.',
          control: 'binding',
          required: true,
          binding_kinds: ['person', 'role'],
        },
        {
          key: 'task',
          label: 'Task',
          help: 'What the person is asked.',
          control: 'text',
          required: false,
        },
      ],
      structure: [],
      yaml_only: [],
    },
  },
  insertable: [],
}

const SCHEMA = {
  properties: {
    bindings: {
      additionalProperties: { propertyNames: { enum: ['owner', 'agent', 'person', 'role'] } },
    },
  },
}

const DEFINITION = {
  dsl: 1,
  workflow: 'support-watch',
  goal: 'Tell finance',
  bindings: { writer: { agent: 'default' } },
  do: [
    { draft: { agent: '$bindings.writer', task: 'Draft it' } },
    { person: { human: '', task: '' } },
  ],
}

const PEOPLE = { data: [{ user_id: 'u1', email: 'ada@example.com', name: 'Ada Lovelace' }] }

const api = {
  GET: vi.fn(async () => ({ data: PEOPLE, response: new Response(null, { status: 200 }) })),
} as unknown as ApiClient

const client = { previewEdits: () => new Promise<EditPreview>(() => {}) }

function Harness({ watch }: { watch: (editor: WorkflowEditor) => void }) {
  const forms = useFormSections()
  const editor = useWorkflowEditor({ client, id: 'wf-1', start: { head: 3, from: 3 } })
  const seen = useRef(watch)
  seen.current(editor)
  const bindings = useBindingEditor({
    api,
    definition: DEFINITION,
    editor,
    isOwner: true,
    schema: SCHEMA,
  })
  return (
    <>
      <StepPanel
        target={{ kind: 'step', name: 'person' }}
        editor={{
          preview: { definition: DEFINITION },
          revision: editor.revision,
          apply: editor.apply,
        }}
        catalogue={CATALOGUE}
        contracts={new Map()}
        placed={[]}
        forms={forms}
        catalogueState="ready"
        onClose={() => {}}
        bindings={bindings.tools}
      />
      {bindings.dialog}
    </>
  )
}

describe('adding a binding from a step field', () => {
  it('sets the field to the new binding in one undoable change and keeps the step a person step', async () => {
    const user = userEvent.setup()
    let editor: WorkflowEditor | undefined
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <Harness watch={(now) => (editor = now)} />
      </QueryClientProvider>,
    )
    const panel = screen.getByRole('region', { name: 'Person' })
    expect(within(panel).getByText(/use Add a binding… to add one/)).toBeInTheDocument()
    await user.click(within(panel).getByRole('button', { name: 'Add a binding…' }))

    const dialog = await screen.findByRole('dialog', { name: 'Add a binding' })
    const name = within(dialog).getByRole('textbox', { name: /Name/ })
    expect(name).toHaveValue('person_2')
    await user.type(within(dialog).getByRole('combobox', { name: /Person/ }), 'ada')
    await user.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Add it' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() =>
      expect(editor?.ops).toEqual([
        { op: 'set_binding', name: 'person_2', value: { person: 'ada@example.com' } },
        { op: 'set', step: 'person', field: 'human', value: '$bindings.person_2' },
      ]),
    )
    expect(within(panel).getByRole('combobox', { name: /Person/ })).toHaveTextContent('Person 2')

    editor?.undo()
    await waitFor(() => expect(editor?.ops).toEqual([]))
  })
})
