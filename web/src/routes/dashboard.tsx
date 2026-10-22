import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { homeDashboardApi } from '../features/dashboard/api'
import { Composer } from '../features/dashboard/HomeAsk'
import { CustomizeLink, HomeArrangeBar, HomeCustomize } from '../features/dashboard/HomeCustomize'
import { HomeBlocks, useHomeSummary } from '../features/dashboard/HomePage'
import { DEFAULT_LAYOUT, useHomeLayout } from '../features/dashboard/homeLayout'
import { firstName, greeting } from '../features/dashboard/model'
import { LandingPage } from '../patterns'

export const Route = createFileRoute('/dashboard')({
  component: DashboardRoute,
})

function DashboardRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => homeDashboardApi(api), [api])
  const home = useHomeSummary(api, client, !!bootstrap.user.is_admin)
  const { layout, update } = useHomeLayout(bootstrap.user.id ?? '')
  const [customizing, setCustomizing] = useState(false)
  const [arranging, setArranging] = useState(false)
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const now = new Date()
  const first = firstName(bootstrap.user.name)
  const askHref = bootstrap.instance.support?.find((s) => s.href)?.href ?? '/library'

  useEffect(() => {
    document.title = `Home — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  useEffect(() => {
    if (!arranging || customizing) return
    const leave = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !document.documentElement.hasAttribute('data-arranging'))
        setArranging(false)
    }
    window.addEventListener('keydown', leave)
    return () => window.removeEventListener('keydown', leave)
  }, [arranging, customizing])

  return (
    <LandingPage
      title={first ? `${greeting(now.getHours())}, ${first}` : greeting(now.getHours())}
      aside={arranging ? undefined : <CustomizeLink onClick={() => setArranging(true)} />}
      hero={
        bootstrap.user.can_chat !== false ? (
          <Composer brand={brand} client={client} summary={home.summary} />
        ) : undefined
      }
    >
      <HomeBlocks
        client={client}
        home={home}
        isAdmin={!!bootstrap.user.is_admin}
        layout={layout}
        onCustomize={() => setCustomizing(true)}
        askHref={askHref}
        editing={arranging}
        onLayout={update}
      />
      {arranging && (
        <HomeArrangeBar
          onSections={() => setCustomizing(true)}
          onReset={() => update(DEFAULT_LAYOUT)}
          onDone={() => setArranging(false)}
        />
      )}
      <HomeCustomize
        open={customizing}
        onOpenChange={setCustomizing}
        layout={layout}
        onChange={update}
        connections={home.summary.connections}
      />
    </LandingPage>
  )
}
