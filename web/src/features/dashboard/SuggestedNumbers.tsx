import { useQueries } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { MetricTile, MetricTileGrid } from '../../patterns/MetricTile'
import type { TileCandidate, homeDashboardApi } from './api'
import { candidateKey, storedCandidateQuery } from './livePins'
import { spreadByArtifact } from './numberSuggestions'
import { givesOneNumber, tileLabel, tileView } from './tileView'

type Client = ReturnType<typeof homeDashboardApi>

const BATCH = 8

const MOST_CHECKED = 32

export function SuggestedNumbers({
  client,
  candidates,
  shown,
  busy,
  onPin,
  more,
  fallback,
}: {
  client: Client
  candidates: TileCandidate[]
  shown: number
  busy: boolean
  onPin: (candidate: TileCandidate) => void
  more: ReactNode
  fallback: ReactNode
}) {
  const [reach, setReach] = useState(BATCH)
  const ordered = spreadByArtifact(candidates, MOST_CHECKED, MOST_CHECKED)
  const checked = ordered.slice(0, reach)
  const checks = useQueries({ queries: checked.map((c) => storedCandidateQuery(client, c)) })
  const settled = checks.every((check) => !check.isPending)
  const offers = spreadByArtifact(
    checked.filter((_, i) => {
      const data = checks[i]?.data
      return data !== undefined && givesOneNumber(data)
    }),
    shown,
  )
  const searching = settled && offers.length < shown && reach < ordered.length
  if (searching) setReach(reach + BATCH)
  if (settled && !searching && offers.length === 0) return fallback
  if (!settled || (searching && offers.length === 0))
    return (
      <MetricTileGrid label="Numbers you could pin">
        {Array.from({ length: Math.min(shown, checked.length) }, (_, i) => (
          <MetricTile key={i} label="Loading" state={{ kind: 'loading' }} />
        ))}
      </MetricTileGrid>
    )
  return (
    <>
      <p className="landing-quiet">
        Suggested from artifacts you can open. Pin one and it stays live here.
      </p>
      <MetricTileGrid label="Numbers you could pin">
        {offers.map((c) => {
          const data = checks[checked.indexOf(c)]!.data!
          const view = tileView(data)
          return (
            <MetricTile
              key={candidateKey(c)}
              label={tileLabel(c.query_name, c.description)}
              state={view.state}
              stale={view.stale}
              source={c.artifact_title ?? 'Artifact'}
              updated={data.refreshed_at}
              select={{ pressed: false, onToggle: () => onPin(c), busy, disabled: busy }}
            />
          )
        })}
        {more}
      </MetricTileGrid>
    </>
  )
}
