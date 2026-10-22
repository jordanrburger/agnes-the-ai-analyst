import { InlineStepLabel } from '@keboola/design'
import { CodeBlock } from '../../patterns'
import type { ToolPart } from './model'
import { stepLabels } from './stepLabels'
import { stepMeta, stepVariant } from './steps'
import { argsText, jsonText } from './toolText'

export const StepRow = ({ part, live, now }: { part: ToolPart; live: boolean; now: number }) => {
  const labels = stepLabels(part.tool, part.args)
  const variant = stepVariant(part, live)
  const input = argsText(part.args)
  const output = jsonText(part.result)
  const meta = stepMeta(part, live, now)
  const detail =
    input || output ? (
      <div className="tw:flex tw:flex-col tw:gap-2">
        {input && <CodeBlock label={`${labels.past} input`} code={input} />}
        {output && (
          <CodeBlock
            label={`${labels.past} ${variant === 'error' ? 'error' : 'result'}`}
            code={output}
          />
        )}
      </div>
    ) : undefined
  return (
    <InlineStepLabel variant={variant} meta={meta || undefined} detail={detail}>
      {variant === 'processing' ? labels.present : labels.past}
    </InlineStepLabel>
  )
}
