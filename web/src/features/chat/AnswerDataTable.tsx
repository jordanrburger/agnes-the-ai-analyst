import { Button, Tooltip } from '@keboola/design'
import { Copy, Download, Table2 } from '@keboola/design/icons'
import { memo, useMemo, useState } from 'react'
import { ChatCaption, ChatDataTable } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import { readableName } from './stepLabels'
import { cellText } from './toolText'

export const ANSWER_TABLE_ROWS = 8

const ID_LIKE = /(^|_)(id|year|code|zip|postal|phone)$/i

export const downloadText = (name: string, text: string) => {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const countLabel = (shown: number, total: number, truncated: boolean) => {
  const counted = pluralize(total, 'row', 'rows')
  const rows = truncated ? `first ${counted}` : counted
  return shown < total ? `${shown} of ${rows}` : truncated ? `The ${rows} returned` : rows
}

export const AnswerDataTable = memo(function AnswerDataTable({
  table,
  name,
  title,
}: {
  table: AnswerTable
  name: string
  title: string
}) {
  const [open, setOpen] = useState(false)
  const total = table.rows.length
  const shown = open ? total : Math.min(total, ANSWER_TABLE_ROWS)
  const columns = useMemo(
    () =>
      table.columns.map((key) => ({
        key,
        label: readableName(key),
        numeric:
          !ID_LIKE.test(key) &&
          table.rows.every((row) => row[key] === null || typeof row[key] === 'number'),
      })),
    [table],
  )
  const rows = useMemo(
    () =>
      table.rows
        .slice(0, shown)
        .map((row) => table.columns.map((column) => cellText(column, row[column]))),
    [table, shown],
  )
  return (
    <ChatDataTable
      columns={columns}
      rows={rows}
      scroll={open && total > ANSWER_TABLE_ROWS}
      caption={
        <ChatCaption
          icon={<Table2 />}
          title={title}
          meta={countLabel(shown, total, table.truncated)}
          actions={
            <>
              <Tooltip tooltip="Copy table">
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label="Copy table"
                  onClick={() =>
                    void copyText(tableTsv(table), {
                      copied: 'Table copied. It pastes as columns in Sheets and Excel.',
                    })
                  }
                >
                  <Copy aria-hidden />
                </Button>
              </Tooltip>
              <Tooltip tooltip="Download CSV">
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label="Download CSV"
                  onClick={() => downloadText(`${name || 'agnes-table'}.csv`, tableCsv(table))}
                >
                  <Download aria-hidden />
                </Button>
              </Tooltip>
            </>
          }
        />
      }
      footer={
        total > ANSWER_TABLE_ROWS ? (
          <Button
            variant="invisible"
            size="small"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? 'Show fewer rows' : `Show all ${total} rows`}
          </Button>
        ) : undefined
      }
    />
  )
})
