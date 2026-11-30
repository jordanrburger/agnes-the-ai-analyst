import { Button, MarkdownTable, Table, Tooltip } from '@keboola/design'
import { Copy, Download, Table2 } from '@keboola/design/icons'
import { useMemo, type ComponentProps } from 'react'
import { ChatCaption } from '../../patterns/ChatBlocks'
import { pluralize } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { downloadText } from './AnswerDataTable'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import { unique } from './textTables'

export interface GridNode {
  type: string
  tagName?: string
  value?: string
  children?: GridNode[]
}

const textOf = (node: GridNode): string =>
  node.type === 'text' ? (node.value ?? '') : (node.children ?? []).map(textOf).join('')

const rowsOf = (node: GridNode, out: string[][] = []): string[][] => {
  if (node.tagName === 'tr') {
    out.push(
      (node.children ?? [])
        .filter((cell) => cell.tagName === 'th' || cell.tagName === 'td')
        .map((cell) => textOf(cell).trim()),
    )
  } else (node.children ?? []).forEach((child) => rowsOf(child, out))
  return out
}

const NUMBERISH = /^[-+]?[$€£]?\s?-?\d[\d,\s]*(\.\d+)?(\s?[kKmMbB])?(\s?(%|[A-Z]{3}))?$/

const isNumberColumn = (body: string[][], at: number) =>
  body.some((row) => (row[at] ?? '') !== '') &&
  body.every((row) => (row[at] ?? '') === '' || NUMBERISH.test(row[at] ?? ''))

export const numberColumnsOf = (node: GridNode): number[] => {
  const [head, ...body] = rowsOf(node)
  if (!head) return []
  return head.flatMap((_, at) => (isNumberColumn(body, at) ? [at] : []))
}

export const dataTableOf = (node: GridNode): AnswerTable | null => {
  const [head, ...body] = rowsOf(node)
  if (!head || head.length === 0 || body.length === 0) return null
  if (!head.some((_, at) => isNumberColumn(body, at))) return null
  const columns = unique(head)
  return {
    key: 'grid',
    columns,
    rows: body.map((row) =>
      Object.fromEntries(columns.map((column, at) => [column, row[at] ?? ''])),
    ),
    truncated: false,
  }
}

const MAX_ALIGNED = 12

const SORT_FROM = 6

export function AnswerGridTable({
  node,
  className: _className,
  ...rest
}: ComponentProps<'table'> & { node?: GridNode }) {
  const table = useMemo(() => (node ? dataTableOf(node) : null), [node])
  const numbers = useMemo(() => (node ? numberColumnsOf(node) : []), [node])
  const rowCount = useMemo(() => (node ? Math.max(rowsOf(node).length - 1, 0) : 0), [node])
  const aligned = numbers
    .filter((at) => at < MAX_ALIGNED)
    .map((at) => `chat-data--num-${at + 1}`)
    .join(' ')
  return (
    <figure className={`chat-data chat-data--grid ${aligned}`.trim()}>
      <figcaption>
        <ChatCaption
          icon={<Table2 />}
          title="Table"
          meta={pluralize(rowCount, 'row', 'rows')}
          actions={
            table && (
              <>
                <Tooltip tooltip="Copy table" placement="top" triggerAsChild>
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
                <Tooltip tooltip="Download CSV" placement="top" triggerAsChild>
                  <Button
                    variant="invisible"
                    size="icon-xs"
                    aria-label="Download CSV"
                    onClick={() => downloadText('agnes-table.csv', tableCsv(table))}
                  >
                    <Download aria-hidden />
                  </Button>
                </Tooltip>
              </>
            )
          }
        />
      </figcaption>
      <div className="chat-data__body">
        {rowCount >= SORT_FROM ? (
          <MarkdownTable sortable className="chat-data__sortable">
            <Table
              className="chat-data__table"
              containerClassName="chat-data__scroller"
              {...rest}
            />
          </MarkdownTable>
        ) : (
          <Table className="chat-data__table" {...rest} />
        )}
      </div>
    </figure>
  )
}
