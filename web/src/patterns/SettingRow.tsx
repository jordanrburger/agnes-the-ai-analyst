import { Label } from '@keboola/design'
import { useId, type ReactNode } from 'react'
import './SettingRow.css'

export interface SettingRowProps {
  label: ReactNode
  description?: ReactNode
  control: (ids: { labelId: string; descriptionId?: string; controlId: string }) => ReactNode
  layout?: 'inline' | 'stacked'
  error?: ReactNode
  disabled?: boolean
}

export function SettingRow({
  label,
  description,
  control,
  layout = 'inline',
  error,
  disabled = false,
}: SettingRowProps) {
  const base = useId()
  const labelId = `${base}-label`
  const controlId = `${base}-control`
  const descriptionId = description ? `${base}-description` : undefined
  return (
    <div className="setting-row" data-layout={layout} data-disabled={disabled || undefined}>
      <div className="setting-row__text">
        <Label id={labelId} htmlFor={controlId} className="setting-row__label">
          {label}
        </Label>
        {description && (
          <p id={descriptionId} className="setting-row__description">
            {description}
          </p>
        )}
      </div>
      <div className="setting-row__control">{control({ labelId, descriptionId, controlId })}</div>
      {error && (
        <p className="setting-row__error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

export function SettingGroup({ title, children }: { title?: ReactNode; children: ReactNode }) {
  const id = useId()
  return (
    <div className="setting-group" role="group" aria-labelledby={title ? id : undefined}>
      {title && (
        <p id={id} className="setting-group__title">
          {title}
        </p>
      )}
      <div className="setting-group__rows">{children}</div>
    </div>
  )
}
