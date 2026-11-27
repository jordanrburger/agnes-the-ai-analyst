import { ButtonInline, Collapsible } from '@keboola/design'
import { CodeBlock, ResultTable, useSectionSubheadingTag } from '../../patterns'
import { SHOWN_ROWS, rowsCaption, type QueryResult } from './queryResult'

export function QueryRows({
  result,
  output,
  title,
}: {
  result: QueryResult
  output: unknown
  title: string
}) {
  const Subheading = useSectionSubheadingTag()
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Subheading className="tw:m-0 tw:text-sm tw:font-semibold">Data the query read</Subheading>
      <ResultTable
        label={`Rows ${title} read`}
        columns={result.columns}
        rows={result.rows.slice(0, SHOWN_ROWS)}
        caption={rowsCaption(result)}
        empty="The query found no rows."
      />
      <Collapsible>
        <Collapsible.Trigger asChild>
          <ButtonInline>Show the step output</ButtonInline>
        </Collapsible.Trigger>
        <Collapsible.Content className="tw:pt-2">
          <CodeBlock code={JSON.stringify(output, null, 2)} label={`Output of ${title}`} />
        </Collapsible.Content>
      </Collapsible>
    </div>
  )
}
