import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import { AppLink, StateView, type DetailPageProps } from '../../patterns'

export type ArtifactAskContext = components['schemas']['ArtifactAskContext']

export function useArtifactAskPage(
  api: ApiClient,
  artifactId: string,
  version: number | undefined,
  brand: string,
  instanceName: string,
): DetailPageProps<ArtifactAskContext> {
  const query = useQuery({
    queryKey: ['artifact-ask', artifactId, version ?? null],
    queryFn: () =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/ask-context', {
          params: {
            path: { artifact_id: artifactId },
            query: version === undefined ? {} : { v: String(version) },
          },
        }),
      ),
  })
  const title = query.data?.title
  useEffect(() => {
    if (title !== undefined) document.title = `Ask ${brand} — ${title} — ${instanceName}`
  }, [title, brand, instanceName])
  return {
    query,
    loading: 'Loading artifact',
    notFound:
      'This artifact does not exist, or you cannot open it. A link copied from a chat or an editor may have lost a trailing _ or -.',
    failed: (
      <StateView
        state="failed"
        message="Couldn’t load this artifact."
        action={
          <Button variant="secondary" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    ),
    header: (context) => ({
      title: `Ask ${brand}`,
      subtitle: context.title,
      back: { href: context.back_url, label: 'Back to the artifact' },
    }),
    notes: (context) => (
      <StateView
        state="blocked"
        size="page"
        title={`Ask ${brand} is not enabled for this artifact.`}
        message={
          <>
            An Editor turns it on in the {"artifact's"} <em>Ask {brand}</em> panel once the instance
            offers it.
          </>
        }
        action={
          <>
            <Button asChild>
              <AppLink href={context.back_url}>Back to the artifact</AppLink>
            </Button>
            {context.discuss_url && (
              <Button asChild variant="secondary">
                <AppLink href={context.discuss_url}>Discuss in {brand}</AppLink>
              </Button>
            )}
          </>
        }
      />
    ),
    sections: () => [],
  }
}
