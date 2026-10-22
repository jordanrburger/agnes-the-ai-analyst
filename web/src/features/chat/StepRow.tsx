import { InlineStepLabel } from '@keboola/design'
import { CodeBlock } from '../../patterns'
import type { ToolPart } from './model'
import { ResultTable } from './ResultTable'
import { stepLabels } from './stepLabels'
import { stepMeta, stepVariant } from './steps'
import { argsText, errorLine, resultView } from './toolText'

export const StepRow = ({ part, live, now }: { part: ToolPart; live: boolean; now: number }) => {
  const labels = stepLabels(part.tool, part.args)
  const variant = stepVariant(part, live)
  const input = argsText(part.args)
  const result = resultView(part.result)
  const failure = variant === 'error' ? errorLine(part.result) : ''
  const meta = [stepMeta(part, live, now), failure].filter(Boolean).join(' · ')
  const detail =
    input || result.kind !== 'none' ? (
      <div className="tw:flex tw:flex-col tw:gap-2">
        {input && <CodeBlock label={`${labels.past} input`} code={input} />}
        {result.kind === 'text' && (
          <CodeBlock
            label={`${labels.past} ${variant === 'error' ? 'error' : 'result'}`}
            code={result.text}
          />
        )}
        {result.kind === 'table' && (
          <ResultTable markdown={result.markdown} shown={result.shown} total={result.total} />
        )}
      </div>
    ) : undefined
  return (
    <InlineStepLabel variant={variant} meta={meta || undefined} detail={detail}>
      {variant === 'processing' ? labels.present : labels.past}
    </InlineStepLabel>
  )
}
