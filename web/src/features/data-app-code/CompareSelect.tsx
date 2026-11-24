import { Select } from '@keboola/design'
import type { CodeSession } from './useCodeSession'

export function CompareSelect({ session }: { session: CodeSession }) {
  if (session.compareChoices.length < 2) return null
  return (
    <div className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
      <span aria-hidden className="tw:shrink-0 tw:whitespace-nowrap">
        Compare with
      </span>
      <Select
        aria-label="Compare with"
        items={session.compareChoices.map((option) => ({ value: option.key, label: option.label }))}
        value={session.compare.key}
        onValueChange={(value) => {
          if (value) session.setCompare(String(value))
        }}
      />
    </div>
  )
}
