import { ExposureFacts } from './ExposureFacts'
import type { ControlState, ExposureView } from './types'

function fieldLabel(key: string): string {
  const words = key.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function valueText(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'None'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value)
}

export interface ControlChange {
  field: string
  before: string
  after: string
}

export function controlChanges(before: ControlState, after: ControlState): ControlChange[] {
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])]
  return keys
    .filter((key) => JSON.stringify(before[key] ?? null) !== JSON.stringify(after[key] ?? null))
    .map((key) => ({
      field: fieldLabel(key),
      before: valueText(before[key]),
      after: valueText(after[key]),
    }))
}

export interface ControlResultProps {
  before: ControlState
  after: ControlState
  exposure: ExposureView | null | undefined
  exposureBefore?: ExposureView | null
}

export function ControlResult({ before, after, exposure, exposureBefore }: ControlResultProps) {
  const changes = controlChanges(before, after)
  return (
    <div role="status" className="tw:flex tw:flex-col tw:gap-3">
      <section aria-label="What changed" className="tw:flex tw:flex-col tw:gap-1">
        <strong>What changed</strong>
        {changes.length === 0 ? (
          <span>Nothing changed</span>
        ) : (
          <dl
            className="tw:grid tw:gap-x-3 tw:gap-y-1 tw:m-0"
            style={{ gridTemplateColumns: 'auto auto auto auto' }}
          >
            {changes.map((change) => (
              <div key={change.field} className="tw:contents">
                <dt>{change.field}</dt>
                <dd className="tw:m-0 tw:text-muted-foreground">{change.before}</dd>
                <dd className="tw:m-0" aria-hidden="true">
                  →
                </dd>
                <dd className="tw:m-0">{change.after}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>
      {exposureBefore !== undefined && (
        <ExposureFacts title="Remaining Exposure before the action" exposure={exposureBefore} />
      )}
      <ExposureFacts title="Remaining Exposure after the action" exposure={exposure} />
    </div>
  )
}
