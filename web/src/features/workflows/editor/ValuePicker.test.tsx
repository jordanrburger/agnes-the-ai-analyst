import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import type { ContractView, EditOp, EditorCatalogue } from '../types'
import { StepPanel } from './StepPanel'
import { insertReference, usesFromGroups, valueGroups, type EditScope } from './ValuePicker'

const SCOPE: EditScope = {
  bindings: [{ name: 'writer', kind: 'agent' }],
  run: [
    { name: 'previous_success', fields: [] },
    { name: 'input', fields: ['customer'] },
  ],
  steps: [{ name: 'draft', fields: ['text', 'severity'] }],
  loop: [{ name: 'person', fields: [] }],
  rework: true,
}

const TITLES = new Map([['draft', 'Draft summary']])

const CATALOGUE: EditorCatalogue = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {
    agent: {
      label: 'Agent',
      fields: [
        {
          key: 'task',
          label: 'Task',
          help: 'What the agent does.',
          control: 'text_with_refs',
          required: false,
        },
      ],
      structure: [],
      yaml_only: [],
    },
  },
  insertable: [],
}

const DEFINITION = {
  workflow: 'support-watch',
  goal: 'Tell finance',
  bindings: { writer: { agent: 'default' } },
  do: [
    { draft: { title: 'Draft summary', agent: '$bindings.writer', task: 'Draft it' } },
    { notify: { agent: '$bindings.writer', task: 'Send it' } },
  ],
}

function Harness({ apply }: { apply: (op: EditOp) => void }) {
  const forms = useFormSections()
  return (
    <StepPanel
      target={{ kind: 'step', name: 'notify' }}
      editor={{ preview: { definition: DEFINITION, scope: { notify: SCOPE } }, revision: 0, apply }}
      catalogue={CATALOGUE}
      contracts={new Map<string, ContractView>()}
      placed={[]}
      forms={forms}
      catalogueState="ready"
      onClose={() => {}}
    />
  )
}

describe('valueGroups', () => {
  it('lists what the preview says is in scope, in plain words, with the reference to insert', () => {
    const groups = valueGroups(SCOPE, TITLES)
    expect(groups.map((group) => group.label)).toEqual([
      'From an earlier step',
      'From the current item',
      'Why it was sent back',
      'A binding',
      'About this run',
    ])
    expect(groups[0]!.items).toEqual([
      { label: 'Draft summary, all of it', reference: '$draft.output', separator: false },
      {
        label: 'Draft summary: text',
        reference: '$draft.output.text',
        source: 'Draft summary',
        part: 'text',
      },
      {
        label: 'Draft summary: severity',
        reference: '$draft.output.severity',
        source: 'Draft summary',
        part: 'severity',
      },
    ])
    expect(groups[3]!.items).toEqual([{ label: 'Writer (agent)', reference: '$bindings.writer' }])
    expect(groups[4]!.items.map((item) => item.reference)).toEqual([
      '$run.previous_success',
      '$run.input',
      '$run.input.customer',
    ])
  })
})

describe('insertReference', () => {
  it('puts the reference at the caret with a space where words would run together', () => {
    expect(insertReference('Send it', 5, 5, '$draft.output.text')).toEqual({
      value: 'Send $draft.output.text it',
      caret: 23,
    })
    expect(insertReference('Send', 4, 4, '$run.id')).toEqual({ value: 'Send $run.id', caret: 12 })
    expect(insertReference('Send old', 5, 8, '$run.id')).toEqual({
      value: 'Send $run.id',
      caret: 12,
    })
  })
})

describe('Insert a value', () => {
  it('inserts the picked reference into the task at the caret and sends it as a change', async () => {
    const apply = vi.fn()
    render(<Harness apply={apply} />)
    const panel = screen.getByRole('region', { name: 'Notify' })
    const task = within(panel).getByRole('textbox', { name: /Task/ })
    await userEvent.click(task)
    ;(task as HTMLTextAreaElement).setSelectionRange(5, 5)
    await userEvent.click(within(panel).getByRole('button', { name: 'Insert a value into Task' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'From an earlier step' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Draft summary: text' }))
    expect(task).toHaveValue('Send $draft.output.text it')
    expect(apply).toHaveBeenLastCalledWith({
      op: 'set',
      step: 'notify',
      field: 'task',
      value: 'Send $draft.output.text it',
    })
  })
})

describe('usesFromGroups', () => {
  it('names the values a text uses, the most specific item first and each once', () => {
    const groups = [
      {
        label: 'From an earlier step',
        items: [
          { label: 'Status, all of it', reference: '$status.output' },
          { label: 'Status: headline', reference: '$status.output.headline' },
        ],
      },
      {
        label: 'A binding',
        items: [{ label: 'Recipient (email)', reference: '$bindings.recipient' }],
      },
    ]
    expect(
      usesFromGroups(
        'Hi $bindings.recipient: $status.output.headline, $status.output.headline',
        groups,
      ),
    ).toEqual(['Recipient (email)', 'Status: headline'])
    expect(usesFromGroups('No values here', groups)).toEqual([])
  })
})

describe('the Uses line', () => {
  it('names the source step once, then its fields', () => {
    const scope = {
      steps: [{ name: 'read', fields: ['customer', 'car'] }],
      loop: [],
      bindings: [],
      run: [],
      rework: false,
    } as unknown as EditScope
    const groups = valueGroups(scope, new Map([['read', 'Support desk: read ticket']]))
    expect(usesFromGroups('$read.output.customer and $read.output.car', groups)).toEqual([
      'Support desk: read ticket: customer, car',
    ])
  })
})
