import { AppLink } from '../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ProseView } from '../patterns/ProseView'
import { StateView } from '../patterns/StateView'
import { LoadFailed } from '../patterns/LoadFailed'
import { setupAdvancedApi, type SetupAdvancedGuide } from '../features/setup-advanced/api'

export const Route = createFileRoute('/setup-advanced')({
  component: SetupAdvancedRoute,
})

function SetupAdvancedRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => setupAdvancedApi(api), [api])
  const guide = useQuery({ queryKey: ['setup-advanced'], queryFn: () => client.guide() })

  useEffect(() => {
    document.title = `Advanced setup — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <ProseView<SetupAdvancedGuide>
      query={guide}
      header={() => ({
        eyebrow: 'Advanced setup',
        title: 'Go deeper into your AI workspace',
        subtitle:
          "Stuff you don't need on day one but will want by week one — VS Code layout, recommended plugins, multi-model second opinions, custom skills, project workflows, cost guidance. Read top to bottom or jump to whatever you need.",
      })}
      source={(doc) => doc.markdown}
      toc
      layout="cards"
      footer={() => (
        <>
          Just getting started? The <AppLink href="/setup">setup guide</AppLink> covers the first
          hour.
        </>
      )}
      loading="Loading the advanced setup guide…"
      failed={<LoadFailed what="the advanced setup guide" query={guide} />}
      notFound={
        <StateView state="not_found" message="The advanced setup guide is not available." />
      }
    />
  )
}
