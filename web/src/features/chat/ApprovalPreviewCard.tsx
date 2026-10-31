import { Markdown } from '../../patterns/markdown'
import { CodeBlock } from '../../patterns'
import type { ApprovalCard } from './approvalPreview'
import { ApprovalPreviewFrame } from './ApprovalPreviewFrame'
import { TOOL_MARKDOWN_COMPONENTS } from './toolMarkdown'

const Body = ({ body, format }: { body: string; format: ApprovalCard['bodyFormat'] }) => {
  if (format === 'html') return <ApprovalPreviewFrame html={body} />
  if (format === 'text') return <CodeBlock label="Document text" code={body} wrap />
  return (
    <Markdown rhythm="chrome" components={TOOL_MARKDOWN_COMPONENTS}>
      {body}
    </Markdown>
  )
}

export const ApprovalPreviewCard = ({ card }: { card: ApprovalCard }) => (
  <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-md tw:bg-muted tw:p-3">
    {card.title && <h4 className="tw:m-0 tw:text-base tw:font-semibold">{card.title}</h4>}
    {card.quote && (
      <blockquote className="tw:m-0 tw:border-l-2 tw:pl-3 tw:italic">{card.quote}</blockquote>
    )}
    {card.body && <Body body={card.body} format={card.bodyFormat} />}
    {card.cutNotice && (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{card.cutNotice}</p>
    )}
    {card.quoteContext && (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{card.quoteContext}</p>
    )}
  </div>
)
