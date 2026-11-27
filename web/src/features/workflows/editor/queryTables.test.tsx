import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import type { ContractView, EditOp, EditorCatalogue } from '../types'
import { tableItem, type DataSourceChoices } from './agentData'
import { namesIn, quotedName, tablesIn, tablesLine, withTable } from './queryTables'
import { StepPanel } from './StepPanel'

const UPLOAD = 'collection_col_c343_ax_stock_1868d168'

const CHOICES: DataSourceChoices = {
  tables: {
    state: 'ready',
    items: [
      tableItem({ id: 'in.c-crm.parts', name: 'parts', display_name: 'parts' }),
      tableItem({
        id: UPLOAD,
        name: UPLOAD,
        display_name: 'ax_stock',
        description: 'Uploaded file ax_stock in collection uc Axentra demo data',
      }),
    ],
  },
  collections: { state: 'ready', items: [] },
  queryNames: new Map([
    ['in.c-crm.parts', 'parts'],
    [UPLOAD, UPLOAD],
  ]),
  retry: () => {},
}

describe('a table in a fixed query', () => {
  it('quotes the name and starts an empty query or adds it where the query leaves room', () => {
    expect(quotedName('a"b')).toBe('"a""b"')
    expect(withTable('  ', UPLOAD)).toBe(`SELECT *\nFROM "${UPLOAD}"`)
    expect(withTable('SELECT * FROM ', 'parts')).toBe('SELECT * FROM "parts"')
    expect(withTable('SELECT 1', 'parts')).toBe('SELECT 1\n"parts"')
  })

  it('finds the tables a query reads by their quoted or plain names, not in strings or comments', () => {
    expect(namesIn(`SELECT * FROM "${UPLOAD}" -- parts\nWHERE x = 'parts'`)).toEqual(
      new Set(['select', 'from', UPLOAD, 'where', 'x']),
    )
    expect(
      tablesIn(`SELECT * FROM PARTS JOIN "${UPLOAD}" USING (id)`, CHOICES).map((t) => t.name),
    ).toEqual(['parts', 'ax_stock'])
    expect(tablesLine('', CHOICES)).toBe('None yet. Use Insert a table to start the query.')
    expect(tablesLine('SELECT 1 FROM gone', CHOICES)).toMatch(/^None of the tables you can read/)
  })

  it('shows an uploaded table by its file name and says where it came from', () => {
    expect(CHOICES.tables.items[1]).toMatchObject({
      name: 'ax_stock',
      meta: 'Uploaded file ax_stock in collection uc Axentra demo data',
    })
    expect(CHOICES.tables.items[1]?.keywords).toContain(UPLOAD)
    expect(CHOICES.tables.items[0]).toMatchObject({ name: 'parts', meta: 'in.c-crm.parts' })
  })
})

const CATALOGUE = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {
    call: {
      label: 'Action',
      fields: [{ key: 'input', label: 'Inputs', help: '', control: 'inputs', required: false }],
      structure: [],
      yaml_only: [],
    },
  },
  insertable: [],
} as unknown as EditorCatalogue

const QUERY = {
  name: 'agnes.query',
  title: 'Run a fixed query',
  effect: 'read',
  inputs: [
    { name: 'sql', label: 'SQL', help: '', control: 'code', type: 'string', required: true },
  ],
  destinations: [],
} as unknown as ContractView

function Panel({ apply }: { apply: (op: EditOp) => void }) {
  const forms = useFormSections()
  const definition = {
    dsl: 1,
    workflow: 'parts',
    do: [{ stock: { call: 'agnes.query', input: { sql: '' } } }],
  }
  return (
    <StepPanel
      target={{ kind: 'step', name: 'stock' }}
      editor={{ preview: { definition }, revision: 0, apply }}
      catalogue={CATALOGUE}
      contracts={new Map([[QUERY.name, QUERY]])}
      placed={[]}
      forms={forms}
      catalogueState="ready"
      onClose={() => {}}
      dataSources={CHOICES}
    />
  )
}

describe('Run a fixed query in the step panel', () => {
  it('inserts a picked table by its quoted name', async () => {
    const apply = vi.fn()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Panel apply={apply} />
      </QueryClientProvider>,
    )
    expect(
      await screen.findByText('None yet. Use Insert a table to start the query.'),
    ).toBeVisible()
    await userEvent.click(await screen.findByRole('button', { name: 'Insert a table…' }))
    const picker = await screen.findByRole('dialog', { name: 'Insert a table' })
    await userEvent.click(within(picker).getByText('ax_stock'))
    await userEvent.click(within(picker).getByRole('button', { name: 'Insert it' }))
    await waitFor(() =>
      expect(apply).toHaveBeenCalledWith({
        op: 'set',
        step: 'stock',
        field: 'input.sql',
        value: `SELECT *\nFROM "${UPLOAD}"`,
      }),
    )
  })
})
