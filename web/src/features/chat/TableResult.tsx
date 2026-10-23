import { ButtonInline } from '@keboola/design'
import { useMemo, useState } from 'react'
import { CodeBlock } from '../../patterns'
import { ResultTable } from './ResultTable'
import { TABLE_MAX_ROWS, TABLE_PREVIEW_ROWS, tableMarkdown, type ResultRow } from './toolText'

const toggleLabel = (open: boolean, total: number) => {
  if (open) return 'Show less'
  return total <= TABLE_MAX_ROWS
    ? `Show all ${total} rows`
    : `Show first ${TABLE_MAX_ROWS} of ${total} rows`
}

export const TableResult = ({
  columns,
  rows,
}: {
  columns: readonly string[]
  rows: readonly ResultRow[]
}) => {
  const [open, setOpen] = useState(false)
  const [raw, setRaw] = useState(false)
  const total = rows.length
  const shown = Math.min(total, open ? TABLE_MAX_ROWS : TABLE_PREVIEW_ROWS)
  const markdown = useMemo(
    () => tableMarkdown(columns, rows.slice(0, shown)),
    [columns, rows, shown],
  )
  const counted = total > TABLE_PREVIEW_ROWS && (!open || total > TABLE_MAX_ROWS)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <ResultTable markdown={markdown} />
      {counted && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{`Showing ${shown} of ${total} rows.`}</p>
      )}
      {total > TABLE_PREVIEW_ROWS && (
        <ButtonInline color="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {toggleLabel(open, total)}
        </ButtonInline>
      )}
      {total > TABLE_MAX_ROWS && (
        <ButtonInline color="link" aria-expanded={raw} onClick={() => setRaw((o) => !o)}>
          {`Raw JSON (all ${total} rows)`}
        </ButtonInline>
      )}
      {raw && <CodeBlock label="Raw JSON" code={JSON.stringify(rows, null, 2)} />}
    </div>
  )
}
