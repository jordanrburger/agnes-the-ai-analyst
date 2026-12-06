import { useQuery } from '@tanstack/react-query'
import { Fragment, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { CodeBlock, ResourceChip, type Fact } from '../../patterns'
import { workflowsApi } from './api'
import { isRefused } from './errors'
import type { StepDetail } from './present'

export function CollectionName({ api, id }: { api: ApiClient; id: string }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const named = useQuery({
    queryKey: ['collections', id, 'name'],
    queryFn: () => client.collectionName(id),
    retry: (count, error) => !isRefused(error) && count < 2,
    staleTime: 60_000,
  })
  if (named.isPending || (named.isError && !isRefused(named.error)))
    return <ResourceChip kind="collection" name="Collection" size="sm" title={id} />
  if (named.isError || !named.data)
    return (
      <ResourceChip
        kind="collection"
        name="A collection you can't open"
        size="sm"
        state="pending"
        title={id}
      />
    )
  return <ResourceChip kind="collection" name={named.data} size="sm" title={id} />
}

export function ArtifactName({ api, id }: { api: ApiClient; id: string }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const named = useQuery({
    queryKey: ['artifacts', id, 'title'],
    queryFn: () => client.artifactTitle(id),
    retry: (count, error) => !isRefused(error) && count < 2,
    staleTime: 60_000,
  })
  if (named.isPending || (named.isError && !isRefused(named.error)))
    return <ResourceChip kind="recipe" glyph="page" name="Artifact" size="sm" title={id} />
  if (named.isError || !named.data)
    return (
      <ResourceChip
        kind="recipe"
        glyph="page"
        name="An artifact you can't open"
        size="sm"
        state="pending"
        title={id}
      />
    )
  return <ResourceChip kind="recipe" glyph="page" name={named.data} size="sm" title={id} />
}

export function stepFacts(
  does: { text: string; details: StepDetail[] } | undefined,
  api: ApiClient,
): Fact[] {
  if (!does) return [{ label: 'What it does', value: '—' }]
  return [
    { label: 'What it does', value: does.text },
    ...does.details.map((detail) => ({
      label: detail.label,
      value: detail.code ? (
        <CodeBlock code={detail.text} label={detail.label} wrap />
      ) : detail.collection ? (
        <CollectionName api={api} id={detail.collection} />
      ) : detail.artifact ? (
        <ArtifactName api={api} id={detail.artifact} />
      ) : detail.lines ? (
        detail.lines.map((line, index) => (
          <Fragment key={line}>
            {index > 0 && <br />}
            {line}
          </Fragment>
        ))
      ) : (
        detail.text
      ),
    })),
  ]
}
