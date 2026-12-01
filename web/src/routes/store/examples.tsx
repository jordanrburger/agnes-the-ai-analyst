import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ProseView } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { LoadFailed } from '../../patterns/LoadFailed'
import { storeExamplesApi, type GuardrailThresholds } from '../../features/store-examples/api'
import { EXAMPLES_INTRO, examplesMarkdown } from '../../features/store-examples/examples'

export const Route = createFileRoute('/store/examples')({
  component: StoreExamplesRoute,
})

function StoreExamplesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => storeExamplesApi(api), [api])
  const thresholds = useQuery({
    queryKey: ['store-guardrails'],
    queryFn: () => client.guardrails(),
  })

  return (
    <ProseView<GuardrailThresholds>
      query={thresholds}
      header={() => ({
        title: 'Submission examples',
        subtitle: EXAMPLES_INTRO,
        back: { href: '/store/new', label: 'Back to upload' },
      })}
      source={examplesMarkdown}
      toc={false}
      footer={() => <AppLink href="/store/new">← Back to upload</AppLink>}
      loading="Loading submission examples…"
      failed={<LoadFailed what="the submission limits" query={thresholds} />}
      notFound={<StateView state="not_found" message="Submission examples not found." />}
    />
  )
}
