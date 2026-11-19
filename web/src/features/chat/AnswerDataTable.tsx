import { ButtonInline } from '@keboola/design'
import { Copy, Download } from '@keboola/design/icons'
import { useMemo, useState } from 'react'
import { copyText } from '../../patterns/useCopy'
import { AnswerMarkdown } from './AnswerMarkdown'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import { TABLE_MAX_ROWS, tableMarkdown } from './toolText'

export const ANSWER_TABLE_ROWS = 8

const download = (name: string, text: string) => {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export const AnswerDataTable = ({ table, name }: { table: AnswerTable; name: string }) => {
  const [open, setOpen] = useState(false)
  const total = table.rows.length
  const shown = Math.min(total, open ? TABLE_MAX_ROWS : ANSWER_TABLE_ROWS)
  const markdown = useMemo(
    () => tableMarkdown(table.columns, table.rows.slice(0, shown)),
    [table, shown],
  )
  const copy = () =>
    copyText(tableTsv(table), {
      copied: 'Table copied. It pastes as columns in Sheets and Slack.',
    })
  return (
    <div className="chat-data-table">
      <div className={open && total > ANSWER_TABLE_ROWS ? 'chat-data-table__scroll' : undefined}>
        <AnswerMarkdown text={markdown} streaming={false} />
      </div>
      <div className="chat-data-table__foot">
        {total > ANSWER_TABLE_ROWS && (
          <>
            <span className="chat-data-table__count">
              {open && total > TABLE_MAX_ROWS
                ? `First ${TABLE_MAX_ROWS} of ${total} rows`
                : open
                  ? `All ${total} rows`
                  : `${shown} of ${total} rows`}
            </span>
            <ButtonInline color="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
              {open ? 'Show fewer' : `Show all ${total}`}
            </ButtonInline>
          </>
        )}
        <ButtonInline color="muted" onClick={() => void copy()}>
          <Copy aria-hidden size={13} />
          Copy
        </ButtonInline>
        <ButtonInline
          color="muted"
          onClick={() => download(`${name || 'agnes-table'}.csv`, tableCsv(table))}
        >
          <Download aria-hidden size={13} />
          CSV
        </ButtonInline>
      </div>
    </div>
  )
}
