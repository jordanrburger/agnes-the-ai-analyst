import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { Note, ResourcePicker, type PickerItem } from '../../patterns'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { KEYS } from './api'
import type { ArtifactRowData } from './types'

export interface SpaceRow {
  id: string
  title?: string | null
  space_member_count?: number | null
  capabilities?: { edit?: boolean } | null
}

const SPACES_PAGE = 200
const SPACES_MAX = 2000

export async function loadSpaces(api: ApiClient): Promise<SpaceRow[]> {
  const spaces: SpaceRow[] = []
  while (spaces.length < SPACES_MAX) {
    const { data, error, response } = await api.GET('/api/artifacts', {
      params: {
        query: {
          is_space: true,
          include_trashed: false,
          limit: SPACES_PAGE,
          offset: spaces.length,
        },
      },
    } as never)
    if (error || !response.ok) throw new Error('Spaces couldn’t be loaded.')
    const page = data as unknown as { data?: SpaceRow[]; total?: number }
    const rows = (page.data ?? []).filter(Boolean)
    spaces.push(...rows)
    if (rows.length < SPACES_PAGE || spaces.length >= (page.total ?? 0)) break
  }
  return spaces
}

export function spaceUnavailable(
  space: SpaceRow | undefined,
  spaceId: string,
  artifacts: ArtifactRowData[],
): string | null {
  const others = artifacts.filter((row) => row.id !== spaceId)
  if (others.length === 0) return 'A space can’t hold itself.'
  if (others.every((row) => (row.spaces ?? []).some((parent) => parent.id === spaceId)))
    return 'Already in this space.'
  if (space?.capabilities?.edit !== true) return 'Only the space’s editors can add to it.'
  return null
}

export function memberPairs(
  spaceIds: string[],
  artifacts: ArtifactRowData[],
): { space: string; member: string }[] {
  return spaceIds.flatMap((space) =>
    artifacts.filter((row) => row.id !== space).map((row) => ({ space, member: row.id })),
  )
}

export function AddToSpaceDialog({
  api,
  artifacts,
  onDone,
}: {
  api: ApiClient
  artifacts: ArtifactRowData[]
  onDone: () => void
}) {
  const cache = useQueryClient()
  const spaces = useQuery({ queryKey: [...KEYS.all, 'spaces'], queryFn: () => loadSpaces(api) })
  const byId = new Map((spaces.data ?? []).map((space) => [space.id, space]))
  const noun = pluralWord(artifacts.length, 'it', 'them')
  const items: PickerItem[] = (spaces.data ?? []).map((space) => ({
    id: space.id,
    kind: 'space',
    name: space.title || 'Untitled space',
    meta:
      space.space_member_count == null
        ? undefined
        : pluralize(space.space_member_count, 'document'),
  }))
  return (
    <ResourcePicker
      open
      title={
        artifacts.length === 1
          ? `Add “${artifacts[0]?.title || 'Untitled artifact'}” to a space`
          : `Add ${artifacts.length} artifacts to a space`
      }
      source="artifacts-add-to-space"
      noun={{ one: 'space', other: 'spaces' }}
      empty={
        spaces.isPending
          ? 'Loading spaces…'
          : spaces.isError
            ? 'Spaces couldn’t be loaded. Close this and try again.'
            : 'There are no spaces yet. Make one with New space.'
      }
      kinds={[{ key: 'space', label: 'Spaces', glyph: 'page', items }]}
      unavailable={(item) => spaceUnavailable(byId.get(item.id), item.id, artifacts)}
      footer={
        <Note tone="neutral">
          Adding never shares anything. People who can open the space see the title with a lock
          until they’re given access.
        </Note>
      }
      submitLabel={(count) => (count <= 1 ? `Add ${noun}` : `Add ${noun} to ${count} spaces`)}
      onDismiss={onDone}
      onSubmit={async (chosen) => {
        let added = 0
        const pairs = memberPairs(
          chosen.map((space) => space.id),
          artifacts,
        )
        const total = pairs.length
        try {
          for (const pair of pairs) {
            const { error, response } = await api.PUT(
              '/api/artifacts/{artifact_id}/space-members/{member_id}',
              {
                params: { path: { artifact_id: pair.space, member_id: pair.member } },
                body: {},
              } as never,
            )
            if (error || !response.ok) throw new Error('A space refused it.')
            added += 1
          }
          toast.success(
            chosen.length === 1
              ? `Added to ${chosen[0]?.name ?? 'the space'}`
              : `Added to ${chosen.length} spaces`,
          )
          onDone()
        } catch (failure) {
          const reason = failure instanceof Error ? failure.message : 'The request failed.'
          throw new Error(`${added} of ${total} were added. ${reason} Try the rest again.`, {
            cause: failure,
          })
        } finally {
          await cache.invalidateQueries({ queryKey: KEYS.all })
        }
      }}
    />
  )
}
