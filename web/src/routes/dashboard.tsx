import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { ALL_FEATURES, homeDashboardApi } from '../features/dashboard/api'
import { Composer } from '../features/dashboard/HomeAsk'
import { CustomizeLink, HomeArrangeBar } from '../features/dashboard/HomeCustomize'
import { DayLead, HomeBlocks, daySignals, useHomeSummary } from '../features/dashboard/HomePage'
import { DEFAULT_LAYOUT, useHomeLayout, type HomeLayout } from '../features/dashboard/homeLayout'
import { firstName, greeting } from '../features/dashboard/model'
import { LandingPage } from '../patterns/LandingPage'
import { toast } from '../patterns/toast'

export const Route = createFileRoute('/dashboard')({
  component: DashboardRoute,
})

function DashboardRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const features = bootstrap.home ?? ALL_FEATURES
  const client = useMemo(
    () =>
      homeDashboardApi(api, {
        artifacts: features.artifacts,
        agents: features.agents,
        credential_connection_link: features.credential_connection_link ?? false,
      }),
    [api, features.artifacts, features.agents, features.credential_connection_link],
  )
  const home = useHomeSummary(api, client, !!bootstrap.user.is_admin)
  const remote = useMemo(
    () => ({ load: client.layout, save: client.saveLayout, clear: client.resetLayout }),
    [client],
  )
  const { layout, update } = useHomeLayout(bootstrap.user.id ?? '', remote)
  const [arranging, setArranging] = useState(false)
  const [draft, setDraft] = useState<{ text: string; caret: number; at: number } | null>(null)
  const change = useCallback(
    (next: HomeLayout, message = 'Layout changed') => {
      const before = layout
      if (JSON.stringify(before) === JSON.stringify(next)) return
      update(next)
      toast(message, '', {
        id: 'home-layout',
        action: { label: 'Undo', onClick: () => update(before) },
      })
    },
    [layout, update],
  )
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const now = new Date()
  const first = firstName(bootstrap.user.name)
  const onTrack =
    bootstrap.user.can_chat !== false
      ? (text: string) => setDraft({ text, caret: text.length, at: Date.now() })
      : undefined
  const askHref = bootstrap.instance.support?.find((s) => s.href)?.href ?? '/library'

  useEffect(() => {
    document.title = `Home — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  useEffect(() => {
    if (!arranging) return
    const leave = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      if (document.documentElement.hasAttribute('data-arranging')) return
      const target = event.target instanceof Element ? event.target : null
      if (target?.closest('[role="dialog"], [data-radix-popper-content-wrapper]')) return
      setArranging(false)
    }
    window.addEventListener('keydown', leave)
    return () => window.removeEventListener('keydown', leave)
  }, [arranging])

  return (
    <LandingPage
      title={first ? `${greeting(now.getHours())}, ${first}` : greeting(now.getHours())}
      aside={
        arranging ? (
          <span className="tw:pointer-events-none tw:opacity-0" aria-hidden="true" inert>
            <CustomizeLink onClick={() => undefined} />
          </span>
        ) : (
          <CustomizeLink onClick={() => setArranging(true)} />
        )
      }
      lead={
        <DayLead client={client} home={home} layout={layout} userId={bootstrap.user.id ?? ''} />
      }
      hero={
        bootstrap.user.can_chat !== false ? (
          <Composer
            brand={brand}
            client={client}
            summary={home.summary}
            day={daySignals(home, layout)}
            draft={draft}
          />
        ) : undefined
      }
    >
      <HomeBlocks
        client={client}
        home={home}
        isAdmin={!!bootstrap.user.is_admin}
        layout={layout}
        onCustomize={() => setArranging(true)}
        askHref={askHref}
        editing={arranging}
        onLayout={change}
        userId={bootstrap.user.id ?? ''}
        brand={brand}
        onTrack={onTrack}
        onAsk={
          bootstrap.user.can_chat !== false
            ? (text) => setDraft({ text, caret: text.length, at: Date.now() })
            : undefined
        }
      />
      {arranging && (
        <HomeArrangeBar
          layout={layout}
          onLayout={change}
          onReset={() => change(DEFAULT_LAYOUT)}
          onDone={() => setArranging(false)}
          features={client.features}
          numbers={{ client, brand, onTrack }}
        />
      )}
    </LandingPage>
  )
}
