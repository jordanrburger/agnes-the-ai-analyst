import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ProseView } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { LoadFailed } from '../../patterns/LoadFailed'
import { documentationApi } from '../../features/documentation/api'
import type { DocumentationPage } from '../../features/documentation/types'

export const Route = createFileRoute('/documentation/api')({
  component: ApiReferenceRoute,
})

function ApiReferenceRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => documentationApi(api), [api])
  const reference = useQuery({
    queryKey: ['documentation-api-reference'],
    queryFn: () => client.apiReference(),
  })
  const version = useQuery({
    queryKey: ['api', 'version', 'running'],
    queryFn: () => client.runningVersion(),
    staleTime: Infinity,
  })

  return (
    <ProseView<DocumentationPage>
      query={reference}
      header={(doc) => ({
        eyebrow: `Documentation · ${doc.section}`,
        title: doc.title,
        subtitle: (
          <>
            {doc.summary}{' '}
            {version.data && (
              <>
                <strong>Running version:</strong> {version.data} ·{' '}
              </>
            )}
            Interactive reference: <AppLink href="/docs">Swagger UI</AppLink> ·{' '}
            <AppLink href="/redoc">ReDoc</AppLink>
          </>
        ),
        back: { href: '/documentation', label: 'All documentation' },
      })}
      source={(doc) => doc.markdown}
      loading="Loading the API reference…"
      failed={<LoadFailed what="the API reference" query={reference} />}
      notFound={
        <StateView
          state="not_found"
          message="The API reference is missing from this deployment."
          action={<AppLink href="/documentation">Browse documentation</AppLink>}
        />
      }
    />
  )
}
