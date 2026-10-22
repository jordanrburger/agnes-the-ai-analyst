import { Markdown } from '@keboola/design'
import { TOOL_MARKDOWN_COMPONENTS } from './toolMarkdown'

export const ResultTable = ({ markdown }: { markdown: string }) => (
  <Markdown rhythm="chrome" sortable components={TOOL_MARKDOWN_COMPONENTS}>
    {markdown}
  </Markdown>
)
