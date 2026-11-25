import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { errorCode } from '../../api/errors'
import {
  knowledgeRepositoryApi,
  repositoryKeys,
  type Share,
} from '../../features/knowledge-repository/api'
import {
  repositoryAside,
  repositoryHeader,
  repositorySections,
} from '../../features/knowledge-repository/sections'
import { StopShareDialog } from '../../features/knowledge-repository/StopShareDialog'
import { stoppedFor } from '../../features/knowledge-repository/format'
import { DetailPage } from '../../patterns'
import { toast } from '../../patterns/toast'

export const Route = createFileRoute('/me/knowledge-repository')({
  component: KnowledgeRepositoryRoute,
})

function KnowledgeRepositoryRoute() {
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = useMemo(() => knowledgeRepositoryApi(client), [client])
  const queryClient = useQueryClient()
  const [stopping, setStopping] = useState<Share | null>(null)
  const status = useQuery({ queryKey: repositoryKeys.status, queryFn: api.status })
  const shares = useQuery({ queryKey: repositoryKeys.shares, queryFn: api.shares, retry: false })
  const reads = useQuery({ queryKey: repositoryKeys.reads, queryFn: api.reads, retry: false })
  const sharingOn = errorCode(shares.error) !== 'knowledge_repository_sharing_disabled'

  useEffect(() => {
    document.title = `Your repository — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const stop = useMutation({
    mutationFn: ({ glob, person }: { glob: string; person: string | null }) =>
      api.stop(glob, person),
    onSuccess: (result) => {
      setStopping(null)
      const who = stoppedFor(result.stop.principal, stopping?.principals ?? [])
      toast.success(
        `Stopped sharing ${result.stop.glob} with ${who}. Their next read leaves it out.`,
      )
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: repositoryKeys.shares }),
        queryClient.invalidateQueries({ queryKey: repositoryKeys.status }),
      ])
    },
  })

  return (
    <DetailPage
      query={status}
      loading="Loading your repository…"
      failed="Your repository could not be loaded. Reload to try again."
      notFound="You have no Personal Knowledge Repository."
      header={repositoryHeader}
      aside={repositoryAside}
      sections={() =>
        repositorySections({
          shares,
          reads,
          sharingOn,
          onStop: (share) => {
            stop.reset()
            setStopping(share)
          },
        })
      }
    >
      <StopShareDialog
        key={stopping?.glob ?? 'closed'}
        share={stopping}
        busy={stop.isPending}
        error={stop.error ? humanError(stop.error) : undefined}
        onCancel={() => setStopping(null)}
        onConfirm={(person) => stopping && stop.mutate({ glob: stopping.glob, person })}
      />
    </DetailPage>
  )
}
