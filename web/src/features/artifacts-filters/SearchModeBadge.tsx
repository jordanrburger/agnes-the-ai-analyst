import { useState } from 'react'
import { Badge, ButtonInline } from '@keboola/design'
import type { components } from '../../api/schema'
import { Note } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'

type SearchStats = components['schemas']['ArtifactSearchStats']

function compared(stats: SearchStats) {
  if (stats.vectors_compared == null || stats.compare_ms == null) return null
  const time =
    stats.compare_ms < 1 ? 'under 1 ms' : `${formatNumber(Math.round(stats.compare_ms))} ms`
  return `${pluralize(stats.vectors_compared, 'vector')} compared in ${time}`
}

function summary(stats: SearchStats) {
  const reread = stats.reread ? `top ${formatNumber(stats.reread)} re-read by AI` : null
  return [compared(stats), reread].filter(Boolean).join(' · ')
}

function steps(stats: SearchStats) {
  const vectors = compared(stats)
  return [
    `Your question became a vector of ${formatNumber(stats.dimensions)} numbers`,
    ...(vectors ? [vectors] : []),
    `${pluralize(stats.candidates, 'candidate')} from meaning and words combined`,
    ...(stats.reread ? [`Top ${formatNumber(stats.reread)} re-read by a second AI model`] : []),
  ]
}

function MeaningStats({ stats }: { stats: SearchStats }) {
  const [open, setOpen] = useState(false)
  const line = summary(stats)
  return (
    <>
      {line && <span className="tw:text-sm tw:text-muted-foreground">{line}</span>}
      <ButtonInline aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? 'Hide how it worked' : 'How it worked'}
      </ButtonInline>
      {open && (
        <ol className="tw:m-0 tw:w-full tw:list-inside tw:list-decimal tw:p-0 tw:text-sm tw:text-muted-foreground">
          {steps(stats).map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      )}
    </>
  )
}

export function SearchModeBadge({
  mode,
  stats,
}: {
  mode: 'semantic' | 'degraded'
  stats?: SearchStats | null
}) {
  if (mode === 'semantic')
    return (
      <div
        className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1"
        data-search-mode="semantic"
      >
        <Badge variant="pill" color="gray-inverse">
          Ranked by meaning
        </Badge>
        {stats && <MeaningStats stats={stats} />}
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
