import { act, fireEvent, render, renderHook, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useMemo } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import { toast } from '../../../patterns/toast'
import { diagramModel } from '../diagram'
import type {
  ContractView,
  EditOp,
  EditPreview,
  EditPreviewRequest,
  EditSlot,
  EditorCatalogue,
} from '../types'
import { StructureSection, useStructure, type StructureEditor } from './StructureSection'
import { useWorkflowEditor, PREVIEW_DELAY_MS } from './useWorkflowEditor'

vi.mock('../../../patterns/toast', () => ({
  toast: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  }),
}))

const TITLE = {
  key: 'title',
  label: 'Title',
  help: 'The name people see.',
  control: 'text' as const,
  required: false,
  limits: { min_length: 1, max_length: 80 },
}

const CATALOGUE: EditorCatalogue = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {
    agent: { label: 'Agent', fields: [TITLE], structure: [], yaml_only: [] },
    call: { label: 'Action', fields: [TITLE], structure: [], yaml_only: [] },
    switch: {
      label: 'Decision',
      fields: [TITLE],
      structure: [
        {
          key: 'switch',
          label: 'Cases',
          operations: ['add_case', 'remove_case'],
          limits: { min_items: 1, max_items: 16 },
        },
      ],
      yaml_only: [],
    },
    fork: {
      label: 'At the same time',
      fields: [TITLE],
      structure: [
        {
          key: 'fork',
          label: 'Branches',
          operations: ['add_branch', 'remove_branch'],
          limits: { min_items: 2, max_items: 8 },
        },
      ],
      yaml_only: [],
    },
    for: { label: 'Repeat', fields: [TITLE], structure: [], yaml_only: [] },
  },
  insertable: [
    { kind: 'agent', label: 'Agent', category: 'An agent', icon: 'agent', description: 'Works.' },
    { kind: 'call', label: 'Action', category: 'A system', icon: 'action', description: 'Acts.' },
  ],
}

function stubEditor(apply: (op: EditOp) => void): StructureEditor {
  return {
    ops: [],
    preview: { ops: [] },
    checking: false,
    revision: 0,
    titles: new Map(),
    apply,
    undo: vi.fn(),
  }
}

function Harness({
  name,
  body,
  apply,
  insertMenu = () => [],
}: {
  name: string
  body: Record<string, unknown>
  apply: (op: EditOp) => void
  insertMenu?: (slot: EditSlot) => { label: string; onSelect: () => void }[]
}) {
  const forms = useFormSections()
  return (
    <StructureSection
      name={name}
      body={body}
      definition={{ workflow: 'triage', do: [{ [name]: body }] }}
      catalogue={CATALOGUE}
      editor={stubEditor(apply)}
      forms={forms}
      insertMenu={insertMenu}
    />
  )
}

describe('StructureSection', () => {
  beforeEach(() => vi.mocked(toast.success).mockClear())

  it('adds and removes a decision’s cases and starts steps when no case holds', async () => {
    const apply = vi.fn()
    const pick = vi.fn()
    const insertMenu = vi.fn((slot: EditSlot) => [{ label: 'Agent', onSelect: () => pick(slot) }])
    render(
      <Harness
        name="decide"
        body={{
          switch: [
            { when: true, do: [] },
            { when: false, do: [{ notify: { call: 'slack.post_message' } }] },
            { default: 'end' },
          ],
        }}
        apply={apply}
        insertMenu={insertMenu}
      />,
    )
    const cases = screen.getByRole('region', { name: 'Cases' })
    expect(within(cases).getByText('Case 1: Always')).toBeInTheDocument()
    await userEvent.click(within(cases).getByRole('button', { name: 'Add a case' }))
    expect(apply).toHaveBeenLastCalledWith({ op: 'add_case', step: 'decide' })
    await userEvent.click(within(cases).getByRole('button', { name: 'Actions for case 2' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Remove' }))
    expect(apply).toHaveBeenLastCalledWith({ op: 'remove_case', step: 'decide', index: 1 })
    expect(toast.success).toHaveBeenCalledWith(
      'Removed case 2 of “Decide” and the 1 step in it',
      expect.objectContaining({ action: expect.objectContaining({ label: 'Undo' }) }),
    )

    const otherwise = screen.getByRole('region', { name: 'When no case holds' })
    expect(within(otherwise).getByText('The workflow ends.')).toBeInTheDocument()
    await userEvent.click(within(otherwise).getByRole('button', { name: 'Add a step' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Agent' }))
    expect(pick).toHaveBeenCalledWith({ list: { owner: 'decide', part: 'default' }, after: null })
  })

  it('keeps a decision’s last case and ends the workflow instead of running steps', async () => {
    const apply = vi.fn()
    render(
      <Harness
        name="decide"
        body={{
          switch: [
            { when: '$draft.output.ok', do: [] },
            { default: [{ first: { agent: 'x' } }, { second: { agent: 'y' } }] },
          ],
        }}
        apply={apply}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Actions for case 1' }))
    expect(await screen.findByText('A decision needs at least 1 case.')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    const otherwise = screen.getByRole('region', { name: 'When no case holds' })
    expect(within(otherwise).getByText('Runs 2 steps: “First”, “Second”.')).toBeInTheDocument()
    await userEvent.click(
      within(otherwise).getByRole('button', { name: 'End the workflow instead' }),
    )
    expect(apply.mock.calls.map(([op]) => op)).toEqual([
      { op: 'delete', step: 'first' },
      { op: 'delete', step: 'second' },
    ])
  })

  it('adds, renames and keeps at least two branches that run at the same time', async () => {
    const apply = vi.fn()
    const { rerender } = render(
      <Harness
        name="both"
        body={{ fork: { left: { agent: 'x' }, right: { title: 'Check', do: [] } } }}
        apply={apply}
      />,
    )
    const branches = screen.getByRole('region', { name: 'Branches' })
    await userEvent.click(within(branches).getByRole('button', { name: 'Add a branch' }))
    expect(apply).toHaveBeenLastCalledWith({ op: 'add_branch', step: 'both', branch: 'branch_3' })
    expect(within(branches).getByRole('textbox', { name: 'Title for Check' })).toHaveValue('Check')
    await userEvent.type(within(branches).getByRole('textbox', { name: 'Title for Left' }), 'Plan')
    expect(apply).toHaveBeenLastCalledWith({
      op: 'set',
      step: 'left',
      field: 'title',
      value: 'Plan',
    })
    await userEvent.click(within(branches).getByRole('button', { name: 'Actions for Check' }))
    expect(await screen.findByText('“Both” needs at least 2 branches.')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')

    const full = Object.fromEntries(
      Array.from({ length: 8 }, (_, index) => [`b${index + 1}`, { agent: 'x' }]),
    )
    rerender(<Harness name="both" body={{ fork: full }} apply={apply} />)
    expect(screen.getByRole('button', { name: 'Add a branch' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('switches a loop between a list and a condition', async () => {
    const apply = vi.fn()
    render(
      <Harness
        name="each"
        body={{ for: { in: '$people.output.list', max_iterations: 5, do: [] } }}
        apply={apply}
      />,
    )
    const mode = screen.getByRole('combobox', { name: /Repeats/ })
    expect(mode).toHaveTextContent('For each item of a list')
    await userEvent.click(mode)
    await userEvent.click(await screen.findByRole('option', { name: 'While a condition holds' }))
    expect(apply.mock.calls.map(([op]) => op)).toEqual([
      { op: 'set', step: 'each', field: 'for.while', value: '' },
      { op: 'set', step: 'each', field: 'for.in', value: null },
    ])
  })
})

const SLACK: ContractView = {
  name: 'slack.post_message',
  title: 'Slack: post a message',
  provider: 'slack',
  effect: 'write',
  via: 'call',
  inputs: [],
  destinations: [],
}

const BASE = {
  workflow: 'triage',
  do: [{ draft: { title: 'Draft summary', agent: '$bindings.writer', task: 'Draft it' } }],
}

function previewOf(definition: Record<string, unknown>, ops: EditPreview['ops']): EditPreview {
  return {
    base_version: 7,
    head_version: 7,
    definition,
    valid: true,
    errors: [],
    warnings: [],
    yaml: '',
    changes: { steps: [], other: [] },
    ops,
    scope: {},
  }
}

describe('useStructure', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  function mount() {
    const calls: { body: EditPreviewRequest; resolve: (preview: EditPreview) => void }[] = []
    const client = {
      previewEdits: vi.fn(
        (_id: string, body: EditPreviewRequest) =>
          new Promise<EditPreview>((resolve) => calls.push({ body, resolve })),
      ),
    }
    const select = vi.fn()
    const hook = renderHook(() => {
      const editor = useWorkflowEditor({ client, id: 'wf-1', start: { head: 7, from: 7 } })
      const forms = useFormSections()
      const definition = editor.preview?.definition
      const model = useMemo(
        () => (definition ? diagramModel(definition, { edit: true }) : null),
        [definition],
      )
      const structure = useStructure({
        editor,
        model,
        definition,
        catalogue: CATALOGUE,
        loading: false,
        contracts: new Map([[SLACK.name, SLACK]]),
        instance: false,
        forms,
        select,
      })
      return { editor, model, structure }
    })
    return { calls, select, hook }
  }

  async function answer(
    call: { resolve: (preview: EditPreview) => void } | undefined,
    preview: EditPreview,
  ) {
    await act(async () => {
      call?.resolve(preview)
      await Promise.resolve()
    })
  }

  it('inserts an action with its contract and then selects the new step', async () => {
    const { calls, select, hook } = mount()
    await answer(calls[0], previewOf(BASE, []))
    const slot = hook.result.current.model!.slots.find((entry) => entry.after === 'draft')!
    const action = hook.result.current.structure
      .insertMenu(slot.id)
      .find((item) => item.label === 'Action')!
    act(() => action.items![0]!.onSelect!())
    await act(async () => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    expect(calls[1]!.body.ops).toEqual([
      {
        op: 'insert',
        slot: { list: { owner: null, part: 'do' }, after: 'draft' },
        kind: 'call',
        title: 'Slack: post a message',
      },
    ])
    const inserted = { ...BASE, do: [...BASE.do, { action: { call: '' } }] }
    await answer(calls[1], previewOf(inserted, [{ index: 0, applied: true, name: 'action' }]))
    expect(select).not.toHaveBeenCalled()
    await act(async () => vi.advanceTimersByTime(PREVIEW_DELAY_MS))
    expect(calls[2]!.body.ops![1]).toEqual({
      op: 'set',
      step: 'action',
      field: 'call',
      value: 'slack.post_message',
    })
    const chosen = { ...BASE, do: [...BASE.do, { action: { call: 'slack.post_message' } }] }
    await answer(
      calls[2],
      previewOf(chosen, [
        { index: 0, applied: true, name: 'action' },
        { index: 1, applied: true },
      ]),
    )
    expect(select).toHaveBeenCalledWith({ kind: 'step', name: 'action' })
  })

  it('deletes a step from its ⋯ menu and takes it back with Undo in the toast', async () => {
    const { calls, hook } = mount()
    await answer(calls[0], previewOf(BASE, []))
    const node = [...hook.result.current.model!.info].find(([, meta]) => meta.stepKey)![0]
    const menu = hook.result.current.structure.cardMenu(node)
    expect(menu.map((item) => item.label)).toEqual([
      'Move earlier',
      'Move later',
      'Move to…',
      'Delete',
    ])
    act(() => menu[3]!.onSelect!())
    expect(hook.result.current.editor.ops).toEqual([{ op: 'delete', step: 'draft' }])
    const [text, options] = vi.mocked(toast.success).mock.lastCall!
    expect(text).toBe('Deleted “Draft summary”')
    act(() => options!.action!.onClick())
    expect(hook.result.current.editor.ops).toEqual([])
  })

  it('moves a step to the place picked in Move to…', async () => {
    const { calls, hook } = mount()
    const two = {
      ...BASE,
      do: [...BASE.do, { ask: { human: '$bindings.boss', task: 'Check it' } }],
    }
    await answer(calls[0], previewOf(two, []))
    const node = [...hook.result.current.model!.info].find(
      ([, meta]) => meta.stepKey === 'draft',
    )![0]
    const menu = hook.result.current.structure.cardMenu(node)
    act(() => menu.find((item) => item.label === 'Move to…')!.onSelect!())
    render(<>{hook.result.current.structure.dialog}</>)
    const dialog = screen.getByRole('dialog', { name: 'Move “Draft summary”' })
    fireEvent.click(within(dialog).getByRole('radio', { name: 'After “Ask”' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Move here' }))
    expect(hook.result.current.editor.ops).toEqual([
      { op: 'move', step: 'draft', slot: { list: { owner: null, part: 'do' }, after: 'ask' } },
    ])
    expect(hook.result.current.structure.dialog).toBeNull()
  })
})
