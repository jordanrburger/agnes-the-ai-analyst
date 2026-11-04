import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { Note, ResourcePicker, type PickerItem } from '../../patterns'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { KEYS } from './api'
import type { ArtifactRowData } from './types'

interface SpaceRow {
  id: string
  title?: string | null
  space_member_count?: number | null
  capabilities?: { edit?: boolean } | null
}

async function loadSpaces(api: ApiClient): Promise<SpaceRow[]> {
  const { data, error, response } = await api.GET('/api/artifacts', {
    params: { query: { is_space: true, include_trashed: false, limit: 200 } },
  } as never)
  if (error || !response.ok) throw new Error('Spaces couldn’t be loaded.')
  return ((data as unknown as { data: SpaceRow[] }).data ?? []).filter(Boolean)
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
  const chosenIds = new Set(artifacts.map((row) => row.id))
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
      unavailable={(item) =>
        chosenIds.has(item.id)
          ? 'A space can’t hold itself.'
          : artifacts.every((row) => (row.spaces ?? []).some((space) => space.id === item.id))
            ? 'Already in this space.'
            : byId.get(item.id)?.capabilities?.edit !== true
              ? 'Only the space’s editors can add to it.'
              : null
      }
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
        const total = chosen.length * artifacts.length
        try {
          for (const space of chosen)
            for (const row of artifacts) {
              const { error, response } = await api.PUT(
                '/api/artifacts/{artifact_id}/space-members/{member_id}',
                {
                  params: { path: { artifact_id: space.id, member_id: row.id } },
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
