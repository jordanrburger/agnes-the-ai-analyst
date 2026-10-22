import { Progress } from '@keboola/design'
import { usedBy } from './model'

export function Popularity({ count, max }: { count: number | null; max: number }) {
  if (count === null) return null
  const share = max > 0 ? Math.round((count / max) * 100) : 0
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <span>{usedBy(count)}</span>
      <span aria-hidden className="tw:inline-block tw:w-12">
        <Progress value={share} size="sm" />
      </span>
    </span>
  )
}
