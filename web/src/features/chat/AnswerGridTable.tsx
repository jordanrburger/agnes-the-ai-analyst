import { Button, cn, MarkdownTable, Table, Tooltip } from '@keboola/design'
import { Copy, Download } from '@keboola/design/icons'
import { useMemo, type ComponentProps } from 'react'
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

export const dataTableOf = (node: GridNode): AnswerTable | null => {
  const [head, ...body] = rowsOf(node)
  if (!head || head.length === 0 || body.length === 0) return null
  const hasNumbers = head.some(
    (_, at) =>
      body.some((row) => (row[at] ?? '') !== '') &&
      body.every((row) => (row[at] ?? '') === '' || NUMBERISH.test(row[at] ?? '')),
  )
  if (!hasNumbers) return null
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

export function AnswerGridTable({
  node,
  className,
  ...rest
}: ComponentProps<'table'> & { node?: GridNode }) {
  const table = useMemo(() => (node ? dataTableOf(node) : null), [node])
  return (
    <MarkdownTable
      sortable
      className="tw:not-prose tw:my-4"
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
    >
      <Table bordered className={cn('tw:!mb-0', className)} {...rest} />
    </MarkdownTable>
  )
}
