import { Markdown } from '@keboola/design'

export const ResultTable = ({
  markdown,
  shown,
  total,
}: {
  markdown: string
  shown: number
  total: number
}) => (
  <div className="tw:flex tw:flex-col tw:gap-1">
    <Markdown rhythm="chrome" sortable>
      {markdown}
    </Markdown>
    {total > shown && (
      <span className="tw:text-xs tw:text-muted-foreground">
        Showing {shown} of {total} rows
      </span>
    )}
  </div>
)
