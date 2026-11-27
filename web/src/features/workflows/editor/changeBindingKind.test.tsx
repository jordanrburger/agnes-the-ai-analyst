import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../../api/client'
import type { EditPreview } from '../types'
import { switchableKinds, useBindingEditor } from './BindingsSection'
import { useWorkflowEditor, type WorkflowEditor } from './useWorkflowEditor'

const SCHEMA = {
  properties: {
    bindings: {
      additionalProperties: { propertyNames: { enum: ['owner', 'agent', 'person', 'role'] } },
    },
  },
}

const DEFINITION = {
  dsl: 1,
  workflow: 'cfo-brief',
  goal: 'Brief the CFO',
  bindings: { cfo: { role: 'lead:Finance' } },
  do: [{ approve: { human: '$bindings.cfo', task: 'Approve it' } }],
}

const PEOPLE = { data: [{ user_id: 'u1', email: 'ada@example.com', name: 'Ada Lovelace' }] }

const api = {
  GET: vi.fn(async () => ({ data: PEOPLE, response: new Response(null, { status: 200 }) })),
} as unknown as ApiClient

const client = { previewEdits: () => new Promise<EditPreview>(() => {}) }

function Harness({ watch }: { watch: (editor: WorkflowEditor) => void }) {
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
      <button type="button" onClick={() => bindings.tools.change('cfo')}>
        Open
      </button>
      {bindings.dialog}
    </>
  )
}

describe('changing the kind of a binding', () => {
  it('lists the other kind a person or role binding can become, first its own', () => {
    expect(switchableKinds('role')).toEqual(['role', 'person'])
    expect(switchableKinds('person')).toEqual(['person', 'role'])
    expect(switchableKinds('email')).toEqual(['email'])
  })

  it('turns a role into a person under the same name, so steps keep pointing at it', async () => {
    const user = userEvent.setup()
    let editor: WorkflowEditor | undefined
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <Harness watch={(now) => (editor = now)} />
      </QueryClientProvider>,
    )
    await user.click(screen.getByRole('button', { name: 'Open' }))
    const dialog = await screen.findByRole('dialog', { name: /Change the binding Cfo/ })
    expect(within(dialog).getByRole('button', { name: 'Change it' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.click(within(dialog).getByRole('combobox', { name: /Kind/ }))
    await user.click(await screen.findByRole('option', { name: 'Person' }))
    await user.type(within(dialog).getByRole('combobox', { name: /Person/ }), 'ada')
    await user.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Change it' }))

    await waitFor(() =>
      expect(editor?.ops).toEqual([
        { op: 'set_binding', name: 'cfo', value: { person: 'ada@example.com' } },
      ]),
    )
  })
})
