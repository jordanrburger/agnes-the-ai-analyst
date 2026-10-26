import { ButtonInline } from '@keboola/design'
import {
  BookOpen,
  ChartLine,
  ChevronDown,
  Database,
  FileText,
  ListChecks,
  Search,
  Table2,
} from '@keboola/design/icons'
import { useId, useState, type ReactNode } from 'react'
import { AppLink, CodeBlock, StatusMark } from '../../patterns'
import { stepMeta, stepTitle, type TrailStep } from './trailSteps'
import type { Citations } from './citation'
import { claimHref } from './sources'

const ICON_SIZE = 14

const iconOf = (step: TrailStep): ReactNode => {
  switch (step.kind) {
    case 'query':
      return <Database aria-hidden size={ICON_SIZE} />
    case 'metric':
      return <ChartLine aria-hidden size={ICON_SIZE} />
    case 'glossary':
    case 'glossary-search':
      return <BookOpen aria-hidden size={ICON_SIZE} />
    case 'search':
      return <Search aria-hidden size={ICON_SIZE} />
    case 'document':
      return <FileText aria-hidden size={ICON_SIZE} />
    case 'table':
      return <Table2 aria-hidden size={ICON_SIZE} />
  }
}

const linkOf = (step: TrailStep) => {
  if (step.failed || step.pending) return null
  if (step.kind === 'metric') {
    return { label: 'Open the definition', href: claimHref({ kind: 'metric', ref: step.id }) }
  }
  if (step.kind === 'glossary') {
    return { label: 'Open the term', href: claimHref({ kind: 'glossary', ref: step.id }) }
  }
  if (step.kind === 'table') {
    return { label: 'Open the table', href: claimHref({ kind: 'table', ref: step.id }) }
  }
  return null
}

const StepDetail = ({
  step,
  citations,
  anchor,
}: {
  step: TrailStep
  citations: Citations | undefined
  anchor: string
}) => {
  const link = linkOf(step)
  return (
    <>
      {step.kind === 'query' && step.filters && (
        <p className="tw:m-0 tw:text-sm">
          <span className="tw:text-muted-foreground">Filtered by </span>
          <code>{step.filters}</code>
        </p>
      )}
      {step.kind === 'query' && <CodeBlock code={step.sql} label="SQL" wrap />}
      {link && link.href && (
        <AppLink className="tw:text-sm" href={link.href} target="_blank" rel="noopener noreferrer">
          {link.label}
        </AppLink>
      )}
      {step.kind === 'search' && step.hits.length > 0 && (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-wrap tw:gap-2 tw:p-0">
          {step.hits.map((hit, index) => (
            <li key={hit.filename}>
              <ButtonInline
                color="link"
                disabled={!citations}
                onClick={() =>
                  citations?.onOpen(
                    { kind: 'document', ref: hit.filename, verified: true },
                    `${anchor}:${index}`,
                  )
                }
              >
                <span className="tw:inline-flex tw:items-center tw:gap-1">
                  <FileText aria-hidden size={ICON_SIZE} />
                  {hit.filename}
                </span>
              </ButtonInline>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

export const AnswerTrail = ({
  steps,
  citations,
  anchor,
}: {
  steps: readonly TrailStep[]
  citations: Citations | undefined
  anchor: string
}) => {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  if (steps.length === 0) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <ButtonInline
        color="link"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="tw:inline-flex tw:items-center tw:gap-2">
          <ListChecks aria-hidden size={ICON_SIZE} />
          <span className="tw:font-medium">How I got this</span>
          <ChevronDown
            aria-hidden
            size={ICON_SIZE}
            style={{ transform: open ? 'rotate(180deg)' : undefined }}
          />
        </span>
      </ButtonInline>
      <ol
        id={panelId}
        hidden={!open}
        className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0"
      >
        {steps.map((step, index) => {
          const meta = stepMeta(step)
          return (
            <li
              key={`${index}-${step.kind}`}
              className="tw:flex tw:flex-col tw:gap-1 tw:border-l tw:border-border tw:pl-3"
            >
              <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
                <span aria-hidden className="tw:text-muted-foreground">
                  {iconOf(step)}
                </span>
                <span className="tw:font-medium">{stepTitle(step)}</span>
                {step.failed ? (
                  <StatusMark tone="failed" label={meta} compact />
                ) : (
                  meta && <span className="tw:text-muted-foreground">{meta}</span>
                )}
              </span>
              <StepDetail step={step} citations={citations} anchor={`${anchor}:${index}`} />
            </li>
          )
        })}
      </ol>
    </div>
  )
}
