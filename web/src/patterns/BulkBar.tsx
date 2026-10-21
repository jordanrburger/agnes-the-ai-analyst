import { Button, Tooltip } from '@keboola/design'
import { useElementHeight } from './useElementHeight'

export interface BulkAction {
  label: string
  onClick: () => void
  tone?: 'danger'
  disabled?: boolean
  disabledReason?: string
}

export interface BulkBarProps {
  count: number
  label: string
  actions: BulkAction[]
  onClear: () => void
  busy?: boolean
}

export function BulkBar({ count, label, actions, onClear, busy = false }: BulkBarProps) {
  const [cardRef, cardHeight] = useElementHeight()
  if (count === 0) return null
  return (
    <>
      <div className="bulk-bar__clearance" aria-hidden="true" style={{ height: cardHeight }} />
      <div className="bulk-bar">
        <div ref={cardRef} className="bulk-bar__card" role="group" aria-label={label}>
          <span className="bulk-bar__count" aria-live="polite">
            {count} selected
          </span>
          <span className="bulk-bar__actions">
            {actions.map((action) => {
              const button = (
                <Button
                  key={action.label}
                  type="button"
                  size="small"
                  variant={action.tone === 'danger' ? 'danger' : 'secondary'}
                  disabled={busy || action.disabled}
                  onClick={action.onClick}
                >
                  {action.label}
                </Button>
              )
              if (!action.disabled || !action.disabledReason) return button
              return (
                <Tooltip key={action.label} tooltip={action.disabledReason} triggerAsChild>
                  <span className="tw:inline-flex" tabIndex={0}>
                    {button}
                  </span>
                </Tooltip>
              )
            })}
          </span>
          <Button type="button" size="small" variant="inline" disabled={busy} onClick={onClear}>
            Clear
          </Button>
        </div>
      </div>
    </>
  )
}
