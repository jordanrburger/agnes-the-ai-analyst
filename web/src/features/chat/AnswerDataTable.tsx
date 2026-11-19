import { ButtonInline } from '@keboola/design'
import { Copy, Download } from '@keboola/design/icons'
import { memo, useMemo, useState } from 'react'
import { copyText } from '../../patterns/useCopy'
import { useLookNext } from '../../patterns'
import { Markdown } from '../../patterns/markdown'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import { TABLE_MAX_ROWS, tableMarkdown } from './toolText'

export const ANSWER_TABLE_ROWS = 8

const countLabel = (open: boolean, shown: number, total: number, truncated: boolean) => {
  const returned = truncated ? `the first ${total} rows returned` : `${total} rows`
  if (!open) return total > shown ? `${shown} of ${returned}` : `All ${returned}`
  return total > shown ? `First ${shown} of ${returned}` : `All ${returned}`
}

const download = (name: string, text: string) => {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const AnswerDataTable = memo(function AnswerDataTable({
  table,
  name,
}: {
  table: AnswerTable
  name: string
}) {
  const next = useLookNext()
  const [open, setOpen] = useState(false)
  const total = table.rows.length
  const shown = Math.min(total, open ? TABLE_MAX_ROWS : ANSWER_TABLE_ROWS)
  const markdown = useMemo(
    () => tableMarkdown(table.columns, table.rows.slice(0, shown)),
    [table, shown],
  )
  const copy = () =>
    copyText(tableTsv(table), {
      copied: 'Table copied. It pastes as columns in Sheets and Excel.',
    })
  return (
    <div className="chat-data-table">
      <div className={open && total > ANSWER_TABLE_ROWS ? 'chat-data-table__scroll' : undefined}>
        <Markdown.Root headingScale={next ? 'compact' : undefined}>
          <Markdown.Block>{markdown}</Markdown.Block>
        </Markdown.Root>
      </div>
      <div className="chat-data-table__foot">
        {(total > ANSWER_TABLE_ROWS || table.truncated) && (
          <span className="chat-data-table__count">
            {countLabel(open, shown, total, table.truncated)}
          </span>
        )}
        {total > ANSWER_TABLE_ROWS && (
          <ButtonInline color="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
            {open ? 'Show fewer' : `Show all ${total}`}
          </ButtonInline>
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
})
