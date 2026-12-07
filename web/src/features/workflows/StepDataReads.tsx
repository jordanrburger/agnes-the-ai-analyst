import {
  CodeBlock,
  CollapsibleList,
  StatusMark,
  useSectionSubheadingTag,
  type CollapsibleListItem,
} from '../../patterns'
import {
  dataLimitsOf,
  dataReadsOf,
  limitsLine,
  readAmount,
  readHeadline,
  readProblem,
  type DataRead,
} from './dataReads'
import type { RunStep } from './types'

function ReadMark({ read }: { read: DataRead }) {
  return read.outcome === 'failed' ? <StatusMark tone="failed" /> : null
}

export function StepDataReads({
  step,
  title,
  names,
}: {
  step: RunStep
  title: string
  names: ReadonlyMap<string, string>
}) {
  const Subheading = useSectionSubheadingTag()
  const reads = dataReadsOf(step.data_reads)
  if (reads.length === 0) return null
  const limits = dataLimitsOf(step.data_limits)
  const items: (CollapsibleListItem & { words: string[] })[] = reads.map((read, index) => {
    const amount = readAmount(read)
    const problem = readProblem(read)
    const headline = readHeadline(read, names)
    return {
      id: `read-${index}`,
      words: [headline, amount ?? ''],
      summary: (
        <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-2">
          <ReadMark read={read} />
          <span>
            {[headline, amount ?? (read.outcome === 'refused' ? 'refused' : null)]
              .filter(Boolean)
              .join(' · ')}
          </span>
        </span>
      ),
      detail:
        problem || read.sql ? (
          <div className="tw:flex tw:flex-col tw:gap-2">
            {problem ? <p className="tw:m-0 tw:text-sm">{problem}</p> : null}
            {read.sql ? <CodeBlock code={read.sql} label={`Query ${index + 1}`} wrap /> : null}
          </div>
        ) : undefined,
      defaultOpen: true,
    }
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Subheading className="tw:m-0 tw:text-sm tw:font-semibold">Data the agent read</Subheading>
      <CollapsibleList
        search={{ text: (item) => item.words, noun: { one: 'read', other: 'reads' } }}
        label={`Data the agent read in ${title}`}
        items={items}
        wrap
      />
      {limits ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{limitsLine(limits)}</p>
      ) : null}
    </div>
  )
}
