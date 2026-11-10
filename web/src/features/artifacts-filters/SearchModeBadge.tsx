import { Badge } from '@keboola/design'
import { Note } from '../../patterns'

export function SearchModeBadge({ mode }: { mode: 'semantic' | 'degraded' }) {
  if (mode === 'semantic')
    return (
      <div className="tw:mb-3" data-search-mode="semantic">
        <Badge variant="pill" color="gray-inverse">
          Ranked by meaning
        </Badge>
      </div>
    )
  return (
    <div className="tw:mb-3" data-search-mode="degraded">
      <Note tone="warn" role="status" heading="Ranked by words only">
        This search didn't use meaning ranking.
      </Note>
    </div>
  )
}
