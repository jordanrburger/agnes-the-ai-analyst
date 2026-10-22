import { Markdown } from '@keboola/design'

export const ResultTable = ({ markdown }: { markdown: string }) => (
  <Markdown rhythm="chrome" sortable>
    {markdown}
  </Markdown>
)
