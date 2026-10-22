import { Button, Label, Switch } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ArtifactFrame, BriefCard } from '../../patterns'
import {
  baseline,
  readSeen,
  whatChanged,
  writeSeen,
  type ReadingBoot,
  type Seen,
  type ThreadLike,
} from './model'

export const COMPARE_EVENT = 'agnes:artifact-compare'

function storage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export async function embedSrc(
  api: ApiClient,
  boot: { id: string; url?: string | null },
  version: number,
  vs?: number | null,
): Promise<string | null> {
  if (!boot.url) return null
  const { data, error } = await api.POST('/api/artifacts/{artifact_id}/embed-codes', {
    params: { path: { artifact_id: boot.id } },
    body: { versions: [version] },
  } as never)
  if (error || !data) return null
  const code = (data as { codes?: Record<string, string> }).codes?.[String(version)]
  if (!code) return null
  const params = new URLSearchParams({ c: code })
  if (vs && vs !== version) params.set('vs', String(vs))
  return `${boot.url}/v/${version}/embed?${params.toString()}`
}

export function ArtifactReading({ boot, api }: { boot: ReadingBoot; api: ApiClient }) {
  const [seen] = useState<Seen | null>(() => baseline(boot, readSeen(boot.id, storage())))
  const [dismissed, setDismissed] = useState(false)
  const [highlight, setHighlight] = useState(false)
  const switchId = useId()
  const head = boot.head ?? null
  const trashed = boot.status === 'trashed'

  const threads = useQuery({
    queryKey: ['artifact-reading', 'comments', boot.id],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/artifacts/{artifact_id}/comments', {
        params: { path: { artifact_id: boot.id } },
      } as never)
      if (error || !data) throw new Error('comments')
      return ((data as { data?: ThreadLike[] }).data ?? []) as ThreadLike[]
    },
    enabled: !trashed,
  })

  useEffect(() => {
    if (head === null || trashed) return
    writeSeen(boot.id, { version: head, at: new Date().toISOString() }, storage())
  }, [boot.id, head, trashed])

  const changes = useMemo(
    () => whatChanged(boot, threads.data ?? null, seen),
    [boot, threads.data, seen],
  )
  const highlightFrom = seen && changes.compare ? changes.compare.from : null

  const previewable = !!boot.url && head !== null && !trashed
  return (
    <div className="artifact-reading">
      {previewable && (
        <ArtifactFrame
          className="artifact-reading__frame"
          title={`Preview of ${boot.title}`}
          seed={boot.id}
          openHref={boot.url}
          loadKey={`${head}:${highlight ? (highlightFrom ?? '') : ''}`}
          load={() => embedSrc(api, boot, head, highlight ? highlightFrom : null)}
          note={
            boot.live_data ? (
              <span className="artifact-reading__chip">Live numbers show when you open it</span>
            ) : undefined
          }
        />
      )}
      {(highlightFrom !== null || changes.compare) && previewable && (
        <div className="artifact-reading__bar">
          {highlightFrom !== null && (
            <span className="artifact-reading__toggle">
              <Switch
                id={switchId}
                size="small"
                checked={highlight}
                onCheckedChange={(next) => setHighlight(next === true)}
              />
              <Label htmlFor={switchId}>Highlight what changed since v{highlightFrom}</Label>
            </span>
          )}
          {changes.compare && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              className="artifact-reading__compare"
              onClick={() =>
                document.dispatchEvent(new CustomEvent(COMPARE_EVENT, { detail: changes.compare }))
              }
            >
              Compare v{changes.compare.from} → v{changes.compare.to}
            </Button>
          )}
        </div>
      )}
      {!trashed && !dismissed && changes.items.length > 0 && (
        <BriefCard
          title={changes.title}
          meta={changes.meta ?? undefined}
          items={changes.items}
          onDismiss={seen ? () => setDismissed(true) : undefined}
        />
      )}
      {!trashed && changes.items.length === 0 && changes.quiet && (
        <p className="artifact-reading__quiet">{changes.quiet}</p>
      )}
    </div>
  )
}
