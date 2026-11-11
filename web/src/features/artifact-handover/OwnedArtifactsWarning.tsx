import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { AppLink, Note, StateView } from '../../patterns'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import type { HandoverApi } from './api'

export const HANDOVER_PATH = '/admin/artifact-handover'

export const ownedCountKey = (userId: string) =>
  ['artifact-handover', 'owned-count', userId] as const

export function useOwnedCount(client: HandoverApi, userId: string | null) {
  return useQuery({
    queryKey: ownedCountKey(userId ?? ''),
    queryFn: () => client.ownedBy(userId ?? '', null, 1),
    enabled: userId !== null,
    staleTime: 0,
    retry: false,
  })
}

export function OwnedArtifactsWarning({ owned }: { owned: ReturnType<typeof useOwnedCount> }) {
  if (owned.fetchStatus === 'idle' && owned.isPending) return null
  if (owned.isPending || owned.isFetching)
    return <StateView state="loading" message="Checking which artifacts this person owns" />
  if (owned.isError)
    return (
      <StateView
        state="failed"
        message="Could not check which artifacts this person owns."
        action={
          <Button type="button" variant="secondary" size="small" onClick={() => owned.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const count = owned.data.artifact_count
  if (count === 0) return null
  return (
    <Note tone="warn">
      Owns {pluralize(count, 'artifact')}. Deactivating does not move{' '}
      {pluralWord(count, 'it', 'them')}; you can hand {pluralWord(count, 'it', 'them')} over right
      after, or later on the <AppLink href={HANDOVER_PATH}>artifact handover page</AppLink>.
    </Note>
  )
}
