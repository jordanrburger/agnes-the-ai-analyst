import { useQuery } from '@tanstack/react-query'
import { AppLink, Note, StateView } from '../../patterns'
import { byUrgency, type NoteItem } from '../../patterns/Note'
import type { ArtifactDetailApi } from './api'
import { spaceManageHref, spaceReaderHref } from './model'

export function SpaceContext({
  client,
  artifactId,
  spaceShareId,
  spacePath,
  isSpace,
  readerUrl,
  notes = [],
}: {
  client: ArtifactDetailApi
  artifactId: string
  spaceShareId?: string
  spacePath: string[]
  isSpace: boolean
  readerUrl?: string | null
  notes?: NoteItem[]
}) {
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'spaces'],
    queryFn: () => client.spaces(artifactId),
  })
  const selected = parents.data?.data.find(
    (parent) =>
      Boolean(spaceShareId) &&
      (parent.share_id === spaceShareId || parent.id === spaceShareId),
  )
  const available = parents.data?.data ?? []
  if (
    !isSpace &&
    !parents.isPending &&
    !parents.error &&
    available.length === 0 &&
    !parents.data?.partial
  )
    return notes.length ? <Note items={byUrgency(notes)} /> : null
  const navigation = (
    <span className="tw:flex tw:flex-col tw:gap-2">
      {isSpace && (
        <span>
          <strong>Space homepage</strong>
          {readerUrl && (
            <>
              {' '}
              ·{' '}
              <AppLink
                href={
                  spaceReaderHref(readerUrl, readerUrl, spaceShareId, spacePath) ??
                  readerUrl
                }
              >
                Open space
              </AppLink>
            </>
          )}
          {' · '}
          <AppLink href="#pd-space">Manage space</AppLink>
        </span>
      )}
      {parents.error && (
        <span>
          Could not load spaces.{' '}
          <AppLink href="#pd-space">Retry in space settings</AppLink>
        </span>
      )}
      {available.map((parent) => (
        <span key={parent.id}>
          {selected?.id === parent.id ? 'From space: ' : 'In space: '}
          <strong>{parent.title}</strong>
          {parent.url && (
            <>
              {' '}
              ·{' '}
              <AppLink
                href={
                  selected?.id === parent.id
                    ? (spaceReaderHref(
                        parent.url,
                        readerUrl,
                        spacePath.at(-2),
                        spacePath.slice(0, -1),
                      ) ?? parent.url)
                    : parent.url
                }
              >
                Open space
              </AppLink>
            </>
          )}
          {' · '}
          <AppLink
            href={spaceManageHref(
              parent.id,
              selected?.id === parent.id ? spacePath.at(-2) : undefined,
              selected?.id === parent.id ? spacePath.slice(0, -1) : undefined,
            )}
          >
            Manage space
          </AppLink>
        </span>
      ))}
      {parents.data?.partial && <span>Some spaces are unavailable to you.</span>}
    </span>
  )
  const items: NoteItem[] = [
    ...notes,
    ...(isSpace || !parents.isPending
      ? [{ id: 'artifact-space-context', tone: 'neutral' as const, title: navigation }]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {items.length > 0 && <Note items={byUrgency(items)} />}
      {parents.isPending && <StateView state="loading" message="Loading space context" />}
    </div>
  )
}
