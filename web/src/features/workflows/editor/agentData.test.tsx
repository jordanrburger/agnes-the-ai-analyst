import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import type { EditOp, EditorCatalogue } from '../types'
import type { BindingTools } from './BindingsSection'
import {
  agentDataOf,
  bindingNameFor,
  collectionReferences,
  countInput,
  dataRows,
  dataValue,
  decodeData,
  encodeData,
  withoutCollection,
  withTables,
  type DataSourceChoices,
} from './agentData'
import { pickedData, withoutRow } from './AgentDataField'
import { StepPanel } from './StepPanel'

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
          control: 'text',
          required: true,
        },
        {
          key: 'tools',
          label: 'What the agent may use',
          help: 'The agent only reads with these.',
          control: 'select',
          required: false,
          options: [],
        },
        {
          key: 'data',
          label: 'Agnes data',
          help: 'Tables and collections the agent may query and search itself.',
          control: 'data_sources',
          required: false,
        },
        {
          key: 'budget.queries',
          label: 'Queries',
          help: 'The most queries the agent may run in this step.',
          control: 'number',
          required: false,
          default: 20,
          limits: { minimum: 1, maximum: 200 },
        },
        {
          key: 'budget.rows',
          label: 'Rows',
          help: 'The most rows the agent may read in this step.',
          control: 'number',
          required: false,
          default: 5000,
          limits: { minimum: 1, maximum: 100000 },
        },
      ],
      yaml_only: [],
    },
  },
  insertable: [],
} as unknown as EditorCatalogue

const CHOICES: DataSourceChoices = {
  tables: {
    state: 'ready',
    items: [
      { id: 'axentra_parts', kind: 'table', name: 'Axentra parts' },
      { id: 'collection_col_abc_stock', kind: 'table', name: 'Stock.xlsx', meta: 'stock' },
    ],
  },
  collections: {
    state: 'ready',
    items: [
      { id: 'col_abc', kind: 'collection', name: 'Manuals' },
      { id: 'col_new', kind: 'collection', name: 'Axentra Příručky 2' },
    ],
  },
  queryNames: new Map(),
  retry: () => {},
}

function definitionWith(step: Record<string, unknown>) {
  return {
    dsl: 1,
    workflow: 'parts',
    bindings: { support: { agent: 'default' }, manuals: { collection: 'col_abc' } },
    do: [{ find_part: { title: 'Find the part', agent: '$bindings.support', ...step } }],
  }
}

function tools(): BindingTools {
  return {
    kinds: ['collection'],
    create: vi.fn(),
    put: vi.fn((_entries, done: () => void) => done()),
    change: vi.fn(),
    add: vi.fn(),
    remove: vi.fn(),
  }
}

function Panel({
  definition,
  apply,
  bindings,
  readOnly = false,
}: {
  definition: Record<string, unknown>
  apply: (op: EditOp) => void
  bindings?: BindingTools
  readOnly?: boolean
}) {
  const forms = useFormSections()
  return (
    <StepPanel
      target={{ kind: 'step', name: 'find_part' }}
      editor={{ preview: { definition }, revision: 0, apply }}
      catalogue={CATALOGUE}
      contracts={new Map()}
      placed={[]}
      forms={forms}
      catalogueState="ready"
      onClose={() => {}}
      bindings={bindings}
      readOnly={readOnly}
      dataSources={CHOICES}
    />
  )
}

function renderPanel(props: Parameters<typeof Panel>[0]) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Panel {...props} />
    </QueryClientProvider>,
  )
}

describe('the data of an agent step', () => {
  it('reads a well-formed data key and refuses any other shape', () => {
    expect(agentDataOf(undefined)).toEqual({ tables: [], collections: [] })
    expect(agentDataOf({ tables: ['a'], collections: ['$bindings.m'] })).toEqual({
      tables: ['a'],
      collections: ['$bindings.m'],
    })
    expect(agentDataOf({ tables: 'a' })).toBeNull()
    expect(agentDataOf({ tables: ['a'], extra: true })).toBeNull()
  })

  it('drops the data key when nothing is left and keeps only the lists that have entries', () => {
    expect(dataValue({ tables: [], collections: [] })).toBeNull()
    expect(dataValue({ tables: ['a'], collections: [] })).toEqual({ tables: ['a'] })
    const data = withTables({ tables: ['a'], collections: [] }, ['a', 'b', 'b'])
    expect(data.tables).toEqual(['a', 'b'])
    expect(decodeData(encodeData(data))).toEqual(data)
    expect(encodeData({ tables: [], collections: [] })).toBe('')
    expect(withoutCollection({ tables: [], collections: ['$bindings.m'] }, '$bindings.m')).toEqual({
      tables: [],
      collections: [],
    })
  })

  it('names a new collection binding after the collection, plain and unique', () => {
    expect(bindingNameFor('Axentra Příručky 2')).toBe('axentra_prirucky_2')
    expect(bindingNameFor('2024 manuals')).toBe('collection_2024_manuals')
    expect(bindingNameFor('???')).toBe('collection')
    expect(bindingNameFor('a'.repeat(40))).toHaveLength(32)
  })

  it('reuses a collection binding with the same value and adds one for a new collection', () => {
    const definition = definitionWith({})
    const reused = collectionReferences(definition, [{ id: 'col_abc', name: 'Manuals' }])
    expect(reused).toEqual({ references: ['$bindings.manuals'], created: [] })
    const fresh = collectionReferences(definition, [
      { id: 'col_x', name: 'Manuals' },
      { id: 'col_y', name: 'Manuals' },
      { id: 'col_x', name: 'Manuals' },
    ])
    expect(fresh.created).toEqual([
      { name: 'manuals_2', value: { collection: 'col_x' } },
      { name: 'manuals_3', value: { collection: 'col_y' } },
    ])
    expect(fresh.references).toEqual(['$bindings.manuals_2', '$bindings.manuals_3'])
  })

  it('adds picked tables and collections and removes one row at a time', () => {
    const definition = definitionWith({})
    const next = pickedData(
      { tables: ['axentra_parts'], collections: [] },
      [
        { id: 'axentra_parts', kind: 'table', name: 'Axentra parts' },
        { id: 'stock', kind: 'table', name: 'Stock' },
        { id: 'col_abc', kind: 'collection', name: 'Manuals' },
      ],
      definition,
    )
    expect(next.data).toEqual({
      tables: ['axentra_parts', 'stock'],
      collections: ['$bindings.manuals'],
    })
    expect(next.created).toEqual([])
    expect(withoutRow(next.data, { kind: 'table', value: 'stock' }).tables).toEqual([
      'axentra_parts',
    ])
  })

  it('shows a table by its name with its id, and a collection by its name', () => {
    const rows = dataRows(
      { tables: ['axentra_parts', 'gone'], collections: ['$bindings.manuals', 'col_raw'] },
      definitionWith({}),
      CHOICES,
    )
    expect(rows.map((row) => [row.title, row.sub])).toEqual([
      ['Axentra parts', 'Table · axentra_parts'],
      ['gone', 'Table'],
      ['Manuals', 'Collection'],
      ['col_raw', 'Not a collection binding of this workflow'],
    ])
  })

  it('reads a limit as a whole number of at least one', () => {
    expect(countInput('')).toBeNull()
    expect(countInput('5,000')).toBe(5000)
    expect(countInput('0')).toBe('invalid')
    expect(countInput('ten')).toBe('invalid')
  })
})

describe('Agnes data in the step panel', () => {
  it('lists the tables and collections with their limits, and clears the limits with the last one', async () => {
    const apply = vi.fn()
    renderPanel({
      definition: definitionWith({
        data: { tables: ['axentra_parts'] },
        budget: { queries: 30 },
      }),
      apply,
      bindings: tools(),
    })
    const group = screen.getByRole('region', { name: 'What the agent may use' })
    expect(within(group).getByRole('group', { name: 'Agnes data' })).toBeInTheDocument()
    expect(within(group).getByText('Axentra parts')).toBeInTheDocument()
    expect(within(group).getByText('Table · axentra_parts')).toBeInTheDocument()
    expect(within(group).getByRole('textbox', { name: /Queries/ })).toHaveValue('30')
    const rows = within(group).getByRole('textbox', { name: /Rows/ })
    expect(rows).toHaveValue('')
    expect(rows).toHaveAttribute('placeholder', '5,000')
    expect(within(group).getByText('Not set, so 5,000 applies')).toBeInTheDocument()

    await userEvent.click(
      within(group).getByRole('button', {
        name: 'More for Axentra parts in Tables and collections',
      }),
    )
    await userEvent.click(
      await screen.findByRole('menuitem', { name: 'Remove from Tables and collections' }),
    )
    expect(apply).toHaveBeenCalledWith({ op: 'set', step: 'find_part', field: 'data', value: null })
    expect(apply).toHaveBeenCalledWith({
      op: 'set',
      step: 'find_part',
      field: 'budget.queries',
      value: null,
    })
    await waitFor(() =>
      expect(within(group).queryByRole('textbox', { name: /Queries/ })).toBeNull(),
    )
  })

  it('adds a picked table and a collection that gets its own binding', async () => {
    const apply = vi.fn()
    const bindings = tools()
    renderPanel({ definition: definitionWith({}), apply, bindings })
    const group = screen.getByRole('region', { name: 'What the agent may use' })
    expect(within(group).getByText('None yet, so the agent reads no Agnes data.')).toBeVisible()
    expect(within(group).queryByRole('textbox', { name: /Queries/ })).toBeNull()

    await userEvent.click(within(group).getByRole('button', { name: 'Add data…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add Agnes data' })
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Stock\.xlsx/ }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /Axentra Příručky 2/ }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Add all 2' }))

    expect(bindings.put).toHaveBeenCalledWith(
      [{ name: 'axentra_prirucky_2', value: { collection: 'col_new' } }],
      expect.any(Function),
    )
    expect(apply).toHaveBeenCalledWith({
      op: 'set',
      step: 'find_part',
      field: 'data',
      value: {
        tables: ['collection_col_abc_stock'],
        collections: ['$bindings.axentra_prirucky_2'],
      },
    })
    expect(await within(group).findByRole('textbox', { name: /Queries/ })).toBeVisible()
  })

  it('shows the data without ways to change it when the panel is read-only', () => {
    renderPanel({
      definition: definitionWith({ data: { collections: ['$bindings.manuals'] } }),
      apply: vi.fn(),
      readOnly: true,
    })
    const group = screen.getByRole('region', { name: 'What the agent may use' })
    expect(within(group).getByText('Manuals')).toBeInTheDocument()
    expect(within(group).queryByRole('button', { name: 'Add data…' })).toBeNull()
    expect(within(group).queryByRole('button', { name: /More for Manuals/ })).toBeNull()
    expect(within(group).getByText('Not set, so 20 applies')).toBeInTheDocument()
  })
})
