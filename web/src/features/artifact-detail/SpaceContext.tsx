import { useQuery } from '@tanstack/react-query'
import { AppLink, Note, StateView } from '../../patterns'
import { byUrgency, type NoteItem } from '../../patterns/Note'
import type { ArtifactDetailApi } from './api'
import { InSpaces, spaceHref } from './InSpaces'
import { spaceManageHref, spaceReaderHref } from './model'

export function SpaceContext({
  client,
  artifactId,
  spaceShareId,
  spacePath,
  isSpace,
  canManage = false,
  readerUrl,
  notes = [],
}: {
  client: ArtifactDetailApi
  artifactId: string
  spaceShareId?: string
  spacePath: string[]
  isSpace: boolean
  canManage?: boolean
  readerUrl?: string | null
  notes?: NoteItem[]
}) {
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'spaces'],
    queryFn: () => client.spaces(artifactId),
  })
  const selected = parents.data?.data.find(
    (parent) =>
      Boolean(spaceShareId) && (parent.share_id === spaceShareId || parent.id === spaceShareId),
  )
  const available = parents.data?.data ?? []
  const locked = parents.data?.locked_count ?? 0
  if (!isSpace && !parents.isPending && !parents.error && available.length === 0 && locked === 0)
    return notes.length ? <Note items={byUrgency(notes)} /> : null
  const navigation = (
    <span className="tw:flex tw:flex-col tw:gap-2">
      {isSpace && (
        <span>
          <strong>Space home</strong>
          {readerUrl && (
            <>
              {' · '}
              <AppLink
                href={spaceReaderHref(readerUrl, readerUrl, spaceShareId, spacePath) ?? readerUrl}
              >
                Open space
              </AppLink>
            </>
          )}
          {canManage && (
            <>
              {' · '}
              <AppLink href="#pd-space">Manage space</AppLink>
            </>
          )}
        </span>
      )}
      {parents.error && (
        <span>
          Couldn’t load the spaces this is in.{' '}
          <AppLink href="#pd-space">Try again in Spaces</AppLink>
        </span>
      )}
      <InSpaces
        spaces={available}
        locked={locked}
        href={(parent) =>
          selected?.id === parent.id
            ? spaceManageHref(parent.id, spacePath.at(-2), spacePath.slice(0, -1))
            : spaceHref(parent.id)
        }
      />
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
