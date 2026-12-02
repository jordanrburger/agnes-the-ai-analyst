import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { EditableRows, type EditableColumn, type EditableRowsProps } from './EditableRows'

interface Proposal {
  name: string
  suggested: string
}

const PROPOSALS: Proposal[] = [
  { name: 'list_orders', suggested: 'materialize' },
  { name: 'search_docs', suggested: 'passthrough' },
]

const COLUMNS: EditableColumn[] = [
  {
    id: 'mode',
    header: 'Mode',
    kind: 'choice',
    options: [
      { value: 'materialize', label: 'Materialize' },
      { value: 'passthrough', label: 'Passthrough' },
      { value: 'skip', label: 'Skip' },
    ],
  },
  {
    id: 'exposed',
    header: 'Exposed name',
    kind: 'text',
    enabledWhen: (values) => values.mode !== 'skip',
    validate: (value, values, all) => {
      if (!/^[a-z][a-z0-9_]*$/.test(value)) return 'Use lowercase letters, digits and _.'
      const same = all.filter((other) => other.mode !== 'skip' && other.exposed === value)
      return same.length > 1 ? `${value} is used twice.` : undefined
    },
  },
  {
    id: 'schedule',
    header: 'Schedule',
    kind: 'text',
    placeholder: '0 * * * *',
    enabledWhen: (values) => values.mode === 'materialize',
    validate: (value) => (value.trim() ? undefined : 'Materialize needs a schedule.'),
  },
]

function renderRows(overrides: Partial<EditableRowsProps<Proposal>> = {}) {
  const onSubmit = vi.fn().mockResolvedValue(undefined)
  render(
    <EditableRows<Proposal>
      label="Discovered tools"
      rows={PROPOSALS}
      rowKey={(p) => p.name}
      rowLabel={(p) => p.name}
      describe={{ header: 'Tool', cell: (p) => <code>{p.name}</code> }}
      columns={COLUMNS}
      initial={(p) => ({ mode: p.suggested, exposed: p.name, schedule: '' })}
      submitLabel="Save selected tools"
      busyLabel="Saving…"
      empty={<p>No tools discovered.</p>}
      onSubmit={onSubmit}
      {...overrides}
    />,
  )
  return { onSubmit, user: userEvent.setup() }
}

describe('EditableRows', () => {
  it('renders one row per record with its initial values', () => {
    renderRows()
    const table = screen.getByRole('table', { name: 'Discovered tools' })
    expect(within(table).getAllByRole('row')).toHaveLength(3)
    expect(screen.getByRole('textbox', { name: 'Exposed name for list_orders' })).toHaveValue(
      'list_orders',
    )
    expect(screen.getByRole('radio', { name: 'Passthrough', checked: true })).toBeTruthy()
  })

  it('renders the empty node without rows', () => {
    renderRows({ rows: [] })
    expect(screen.getByText('No tools discovered.')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('disables a cell its row does not use', async () => {
    const { user } = renderRows()
    expect(screen.getByRole('textbox', { name: 'Schedule for search_docs' })).toBeDisabled()
    const mode = screen.getByRole('radiogroup', { name: 'Mode for search_docs' })
    await user.click(within(mode).getByRole('radio', { name: 'Skip' }))
    expect(screen.getByRole('textbox', { name: 'Exposed name for search_docs' })).toBeDisabled()
  })

  it('refuses to save while a cell is invalid and names the problem next to it', async () => {
    const { user, onSubmit } = renderRows()
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    const schedule = screen.getByRole('textbox', { name: 'Schedule for list_orders' })
    expect(schedule).toHaveAttribute('aria-invalid', 'true')
    expect(schedule).toHaveAccessibleDescription('Materialize needs a schedule.')
    expect(screen.getByText('Fix 1 field before saving.')).toBeTruthy()
    expect(onSubmit).not.toHaveBeenCalled()
    await user.type(schedule, '0 * * * *')
    expect(screen.queryByText('Fix 1 field before saving.')).toBeNull()
  })

  it('validates a cell against the other rows', async () => {
    const { user } = renderRows()
    const exposed = screen.getByRole('textbox', { name: 'Exposed name for search_docs' })
    await user.clear(exposed)
    await user.type(exposed, 'list_orders')
    await user.type(screen.getByRole('textbox', { name: 'Schedule for list_orders' }), '@daily')
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(screen.getAllByText('list_orders is used twice.')).toHaveLength(2)
  })

  it('submits every row with its edited values', async () => {
    const { user, onSubmit } = renderRows()
    await user.type(screen.getByRole('textbox', { name: 'Schedule for list_orders' }), '@daily')
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(onSubmit).toHaveBeenCalledWith([
      {
        row: PROPOSALS[0],
        values: { mode: 'materialize', exposed: 'list_orders', schedule: '@daily' },
      },
      { row: PROPOSALS[1], values: { mode: 'passthrough', exposed: 'search_docs', schedule: '' } },
    ])
  })

  it('sends a disabled cell as empty, whatever it held before', async () => {
    const { user, onSubmit } = renderRows()
    await user.type(screen.getByRole('textbox', { name: 'Schedule for list_orders' }), '@daily')
    const mode = screen.getByRole('radiogroup', { name: 'Mode for search_docs' })
    await user.click(within(mode).getByRole('radio', { name: 'Skip' }))
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(onSubmit).toHaveBeenCalledWith([
      expect.objectContaining({
        values: { mode: 'materialize', exposed: 'list_orders', schedule: '@daily' },
      }),
      expect.objectContaining({ values: { mode: 'skip', exposed: '', schedule: '' } }),
    ])
  })

  it('enables a cell that depends on a cell its row no longer uses', async () => {
    const note: EditableColumn = {
      id: 'note',
      header: 'Note',
      kind: 'text',
      enabledWhen: (values) => !values.exposed,
      validate: (value) => (value.trim() ? undefined : 'Say why it is skipped.'),
    }
    const { user, onSubmit } = renderRows({ columns: [...COLUMNS, note] })
    const mode = screen.getByRole('radiogroup', { name: 'Mode for search_docs' })
    await user.click(within(mode).getByRole('radio', { name: 'Skip' }))
    const field = screen.getByRole('textbox', { name: 'Note for search_docs' })
    expect(field).toBeEnabled()
    await user.type(field, 'unused')
    await user.type(screen.getByRole('textbox', { name: 'Schedule for list_orders' }), '@daily')
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(onSubmit).toHaveBeenCalledWith([
      expect.objectContaining({
        values: { mode: 'materialize', exposed: 'list_orders', schedule: '@daily', note: '' },
      }),
      expect.objectContaining({
        values: { mode: 'skip', exposed: '', schedule: '', note: 'unused' },
      }),
    ])
  })

  it('settles two cells that enable each other into one consistent state', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    render(
      <EditableRows<Proposal>
        label="Pair"
        rows={PROPOSALS.slice(0, 1)}
        rowKey={(p) => p.name}
        rowLabel={(p) => p.name}
        columns={[
          { id: 'a', header: 'A', kind: 'text', enabledWhen: (values) => !!values.b },
          { id: 'b', header: 'B', kind: 'text', enabledWhen: (values) => !values.a },
        ]}
        initial={() => ({ a: '', b: 'b' })}
        submitLabel="Save"
        onSubmit={onSubmit}
      />,
    )
    const user = userEvent.setup()
    await user.type(screen.getByRole('textbox', { name: 'A for list_orders' }), 'a')
    expect(screen.getByRole('textbox', { name: 'A for list_orders' })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: 'B for list_orders' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSubmit).toHaveBeenCalledWith([expect.objectContaining({ values: { a: '', b: '' } })])
  })

  it('disables an earlier cell whose later select lost its value', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    render(
      <EditableRows<Proposal>
        label="Targets"
        rows={PROPOSALS.slice(0, 1)}
        rowKey={(p) => p.name}
        rowLabel={(p) => p.name}
        columns={[
          { id: 'note', header: 'Note', kind: 'text', enabledWhen: (values) => !!values.target },
          {
            id: 'target',
            header: 'Target',
            kind: 'select',
            options: [{ value: 'new', label: 'New' }],
          },
        ]}
        initial={() => ({ note: 'keep me', target: 'old' })}
        submitLabel="Save"
        onSubmit={onSubmit}
      />,
    )
    expect(screen.getByRole('textbox', { name: 'Note for list_orders' })).toBeDisabled()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Save' }))
    expect(onSubmit).toHaveBeenCalledWith([
      expect.objectContaining({ values: { note: '', target: '' } }),
    ])
  })

  it('submits every column and keeps values outside the columns', async () => {
    const { user, onSubmit } = renderRows({
      columns: [...COLUMNS.slice(0, 1), { id: 'alias', header: 'Alias', kind: 'text' }],
      initial: (p) => ({ mode: p.suggested, sourceId: '42' }),
    })
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(onSubmit).toHaveBeenCalledWith([
      expect.objectContaining({ values: { mode: 'materialize', alias: '', sourceId: '42' } }),
      expect.objectContaining({ values: { mode: 'passthrough', alias: '', sourceId: '42' } }),
    ])
  })

  it('keeps saved edits until new rows arrive, then starts from them', async () => {
    const onDirtyChange = vi.fn()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const props: EditableRowsProps<Proposal> = {
      label: 'Discovered tools',
      rows: PROPOSALS,
      rowKey: (p) => p.name,
      rowLabel: (p) => p.name,
      describe: { header: 'Tool', cell: (p) => <code>{p.name}</code> },
      columns: COLUMNS,
      initial: (p) => ({ mode: p.suggested, exposed: p.name, schedule: '' }),
      submitLabel: 'Save selected tools',
      onSubmit,
      onDirtyChange,
    }
    const { rerender } = render(<EditableRows<Proposal> {...props} />)
    const user = userEvent.setup()
    await user.type(screen.getByRole('textbox', { name: 'Schedule for list_orders' }), '@daily')
    expect(onDirtyChange).toHaveBeenLastCalledWith(true)
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(onSubmit).toHaveBeenCalled()
    expect(screen.getByRole('textbox', { name: 'Schedule for list_orders' })).toHaveValue('@daily')
    rerender(
      <EditableRows<Proposal> {...props} rows={[{ name: 'list_orders', suggested: 'skip' }]} />,
    )
    expect(screen.getByRole('radio', { name: 'Skip', checked: true })).toBeTruthy()
    expect(onDirtyChange).toHaveBeenLastCalledWith(false)
  })

  it('shows a failed save and keeps the edits', async () => {
    const { user } = renderRows({
      onSubmit: vi.fn().mockRejectedValue(new Error('Server said no')),
    })
    const schedule = screen.getByRole('textbox', { name: 'Schedule for list_orders' })
    await user.type(schedule, '@daily')
    await user.click(screen.getByRole('button', { name: 'Save selected tools' }))
    expect(await screen.findByText('Server said no')).toBeTruthy()
    expect(schedule).toHaveValue('@daily')
  })
})

interface Relation {
  key: string
  name: string
  from: string
  evidence: string
}

const TYPES = [
  { value: 'customer', label: 'Customer' },
  { value: 'order', label: 'Order' },
]

const RELATION_COLUMNS: EditableColumn[] = [
  { id: 'name', header: 'Name', kind: 'text' },
  {
    id: 'from',
    header: 'From',
    kind: 'select',
    options: TYPES,
    placeholder: 'Pick a type',
    validate: (value) => (value ? undefined : 'Pick a type.'),
  },
  { id: 'evidence', header: 'Evidence required', kind: 'toggle' },
]

function renderRelations(rows: Relation[]) {
  const onSubmit = vi.fn().mockResolvedValue(undefined)
  render(
    <EditableRows<Relation>
      label="Relationships"
      rows={rows}
      rowKey={(r) => r.key}
      rowLabel={(r) => r.name || r.key}
      columns={RELATION_COLUMNS}
      initial={(r) => ({ name: r.name, from: r.from, evidence: r.evidence })}
      submitLabel="Save draft"
      empty={<p>No relationships yet.</p>}
      add={{
        label: 'Add relationship',
        create: (entries) => ({
          key: `new_${entries.length + 1}`,
          name: '',
          from: '',
          evidence: 'true',
        }),
      }}
      removable
      onSubmit={onSubmit}
    />,
  )
  return { onSubmit, user: userEvent.setup() }
}

const PLACED: Relation = { key: 'placed', name: 'placed', from: 'customer', evidence: 'false' }

describe('EditableRows add, remove, select and toggle', () => {
  it('offers the add button beside the empty state', async () => {
    const { user } = renderRelations([])
    expect(screen.getByText('No relationships yet.')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Add relationship' }))
    expect(screen.getByRole('textbox', { name: 'Name for new_1' })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'Evidence required for new_1' })).toBeChecked()
  })

  it('sends added rows, leaves removed rows out and validates the select', async () => {
    const { onSubmit, user } = renderRelations([PLACED])
    await user.click(screen.getByRole('button', { name: 'Add relationship' }))
    await user.type(screen.getByRole('textbox', { name: 'Name for new_2' }), 'contains')
    await user.click(screen.getByRole('button', { name: 'Remove placed' }))
    await user.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(screen.getByRole('combobox', { name: 'From for new_2' })).toHaveAttribute(
      'aria-invalid',
      'true',
    )
    expect(onSubmit).not.toHaveBeenCalled()

    await user.type(screen.getByRole('combobox', { name: 'From for new_2' }), 'ord')
    await user.click(await screen.findByRole('option', { name: 'Order' }))
    await user.click(screen.getByRole('checkbox', { name: 'Evidence required for new_2' }))
    await user.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(onSubmit).toHaveBeenCalledWith([
      {
        row: expect.objectContaining({ key: 'new_2' }),
        values: { name: 'contains', from: 'order', evidence: 'false' },
      },
    ])
  })
})

describe('EditableRows filtered drafts', () => {
  it('clears a search without losing hidden edits or bypassing whole-draft validation', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const rows = Array.from({ length: 8 }, (_, index) => ({
      name: `record${index + 1}`,
      suggested: '',
    }))
    function FilteredRows() {
      const [search, setSearch] = useState('')
      return (
        <EditableRows
          label="Records"
          rows={rows}
          rowKey={(row) => row.name}
          rowLabel={(row) => row.name}
          columns={[
            {
              id: 'text',
              header: 'Value',
              kind: 'text',
              validate: (value) => (value.trim() ? undefined : 'Enter a value.'),
            },
          ]}
          initial={(row) => ({ text: row.name })}
          search={{ value: search, onChange: setSearch, searchText: (row) => row.name }}
          onSubmit={onSubmit}
          submitLabel="Save draft"
        />
      )
    }
    render(<FilteredRows />)
    const user = userEvent.setup()
    await user.clear(screen.getByRole('textbox', { name: 'Value for record8' }))
    await user.type(screen.getByRole('textbox', { name: 'Value for record1' }), '-edited')
    const search = screen.getByRole('searchbox', { name: 'Find records' })
    await user.type(search, 'missing')
    expect(screen.queryByRole('textbox', { name: 'Value for record1' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(screen.getByRole('textbox', { name: 'Value for record1' })).toHaveValue('record1-edited')
    await user.type(search, 'record1')
    await user.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(onSubmit).not.toHaveBeenCalled()
    await user.clear(search)
    await user.type(screen.getByRole('textbox', { name: 'Value for record8' }), 'retained')
    await user.type(search, 'record1')
    await user.click(screen.getByRole('button', { name: 'Save draft' }))
    expect(onSubmit).toHaveBeenCalledWith(
      rows.map((row) => ({
        row,
        values: {
          text:
            row.name === 'record1'
              ? 'record1-edited'
              : row.name === 'record8'
                ? 'retained'
                : row.name,
        },
      })),
    )
  })
  it('keeps independent row actions available when editable cells are disabled', async () => {
    const manage = vi.fn()
    const { user } = renderRows({
      disabled: true,
      rowActions: {
        label: (row) => `Actions for ${row.name}`,
        menu: (row) => [{ label: `Manage ${row.name}`, onSelect: () => manage(row.name) }],
      },
    })
    expect(screen.getByRole('textbox', { name: 'Exposed name for list_orders' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Actions for list_orders' }))
    await user.click(screen.getByRole('menuitem', { name: 'Manage list_orders' }))
    expect(manage).toHaveBeenCalledWith('list_orders')
  })
})

describe('EditableRows multi column', () => {
  it('finds an option by its detail or value and stores the value, not the typed text', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <EditableRows<{ key: string }>
        label="Column masks"
        rows={[{ key: 'email' }]}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.key}
        columns={[
          {
            id: 'groups',
            header: 'Reveal to groups',
            kind: 'multi',
            allowCreate: true,
            options: [
              { value: 'okta:00g1', label: 'Finance', detail: 'team_finance' },
              { value: 'support', label: 'Support' },
            ],
          },
        ]}
        initial={() => ({ groups: 'legacy_team' })}
        onChange={onChange}
      />,
    )
    const box = screen.getByRole('combobox')
    await user.type(box, 'team_finance')
    expect(screen.queryByRole('option', { name: /Create/ })).toBeNull()
    await user.click(await screen.findByRole('option', { name: /Finance/ }))
    expect(onChange.mock.lastCall?.[0][0].values.groups).toBe('legacy_team\nokta:00g1')
    await user.type(box, 'okta:00g1')
    expect(screen.queryByRole('option', { name: /Create/ })).toBeNull()
    expect(await screen.findByRole('option', { name: /Finance/ })).toBeDefined()
  })
})
