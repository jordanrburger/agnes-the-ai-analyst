import { ChatNotice } from '@keboola/design'
import { CodeBlock } from '../../patterns'
import { CappedCode } from './CappedCode'
import type { ToolPart } from './model'
import { TableResult } from './TableResult'
import { TextResult } from './TextResult'
import { argPanels, resultView, semanticWarnings } from './toolText'

export const hasStepDetail = (part: ToolPart) =>
  Object.keys(part.args).length > 0 ||
  resultView(part.result, part.state === 'output-error').kind !== 'none'

export const StepDetail = ({ part }: { part: ToolPart }) => {
  const result = resultView(part.result, part.state === 'output-error')
  const warnings = semanticWarnings(part.result)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {argPanels(part.args).map((panel) => (
        <CappedCode key={panel.label} label={panel.label} code={panel.code} />
      ))}
      {result.kind === 'error' && <CodeBlock label="Error" code={result.text} wrap />}
      {result.kind === 'table' && <TableResult columns={result.columns} rows={result.rows} />}
      {result.kind === 'console' && <CodeBlock label="Result" code={result.text} />}
      {result.kind === 'markdown' && <TextResult text={result.text} />}
      {result.kind === 'json' && <CappedCode label="Result" code={result.text} />}
      {warnings && <ChatNotice tone="warn">{warnings}</ChatNotice>}
    </div>
  )
}
