import { Button } from '@keboola/design'
import { EditableRows, type EditableRowEntry } from '../../patterns'
import { newRowKey, type DraftRow } from './draft'

const KEEP = 'keep'
const REMOVE = 'remove'

export interface ListEditorProps {
  label: string
  noun: string
  placeholder: string
  rows: DraftRow[]
  onChange: (rows: DraftRow[]) => void
  dirty: boolean
  onDirtyChange: (dirty: boolean) => void
  pending: boolean
}

export function ListEditor({
  label,
  noun,
  placeholder,
  rows,
  onChange,
  dirty,
  onDirtyChange,
  pending,
}: ListEditorProps) {
  const apply = async (entries: EditableRowEntry<DraftRow>[]) => {
    onChange(
      entries
        .filter(({ values }) => values.action !== REMOVE)
        .map(({ row, values }) => ({ key: row.key, text: (values.text ?? '').trim() })),
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <EditableRows
        label={label}
        rows={rows}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.text || noun}
        describe={{ header: '#', cell: (row) => rows.indexOf(row) + 1 }}
        columns={[
          {
            id: 'text',
            header: noun,
            kind: 'text',
            placeholder,
            enabledWhen: (values) => values.action !== REMOVE,
            validate: (value, values) =>
              values.action !== REMOVE && value.trim() === '' ? `Enter a ${noun}.` : undefined,
          },
          {
            id: 'action',
            header: 'Row',
            kind: 'choice',
            options: [
              { value: KEEP, label: 'Keep' },
              { value: REMOVE, label: 'Remove' },
            ],
          },
        ]}
        initial={(row) => ({ text: row.text, action: KEEP })}
        submitLabel={`Apply ${label.toLowerCase()}`}
        empty={`No ${label.toLowerCase()}.`}
        onSubmit={apply}
        onDirtyChange={onDirtyChange}
        disabled={pending}
      />
      <div>
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={pending}
          disabledReason={dirty ? 'Apply or discard your edits first.' : undefined}
          onClick={() => onChange([...rows, { key: newRowKey(), text: '' }])}
        >
          {`Add ${noun}`}
        </Button>
      </div>
    </div>
  )
}
