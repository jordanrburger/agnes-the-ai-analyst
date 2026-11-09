import { AppLink } from '../../../patterns/AppLink'
import { ButtonInline } from '@keboola/design'
import { useId, useState } from 'react'
import { BASIS_TEXT, DOCUMENTATION_PATH, METRIC_DEFINITIONS, type MetricId } from './definitions'

export interface MetricLabelProps {
  id: MetricId
}

export function MetricLabel({ id }: MetricLabelProps) {
  const [open, setOpen] = useState(false)
  const panelId = useId()
  const metric = METRIC_DEFINITIONS[id]
  return (
    <span className="tw:inline-flex tw:flex-col tw:gap-1">
      <ButtonInline
        type="button"
        color="dark"
        className="tw:min-h-6 tw:underline tw:decoration-dotted"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((value) => !value)}
      >
        {metric.label}
      </ButtonInline>
      {open && (
        <span id={panelId} role="note" className="tw:text-muted-foreground tw:text-sm">
          <span>{metric.definition}</span> <span>{BASIS_TEXT[metric.basis]}</span>{' '}
          <AppLink href={`${DOCUMENTATION_PATH}#${metric.anchor}`}>More about this figure</AppLink>
        </span>
      )}
    </span>
  )
}
