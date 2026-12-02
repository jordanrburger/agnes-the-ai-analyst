import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { chatPreparation } from '../features/chat/preparedChat'
import { ALL_FEATURES, homeDashboardApi } from '../features/dashboard/api'
import { Composer } from '../features/dashboard/HomeAsk'
import { CustomizeLink, HomeArrangeBar } from '../features/dashboard/HomeCustomize'
import {
  DayLead,
  HomeBlocks,
  HomeColumn,
  daySignals,
  useHomeSummary,
} from '../features/dashboard/HomePage'
import { DEFAULT_LAYOUT, useHomeLayout, type HomeLayout } from '../features/dashboard/homeLayout'
import { usePinOrderSnapshot } from '../features/dashboard/Tiles'
import { firstName, greeting } from '../features/dashboard/model'
import { MonitoringHome } from '../features/dashboard/MonitoringHome'
import { useHomeEvents } from '../features/dashboard/homeEvents'
import { readRememberedPlace, returnPlace } from '../features/artifacts-filters/rememberedPlace'
import { usePrepareArtifacts } from '../features/dashboard/prepareArtifacts'
import { routeEntryFor } from '../bootstrap'
import { featureGate } from '../routeGate'
import { leavesShell } from '../routePattern'
import { LandingPage } from '../patterns/LandingPage'
import { formatTimestamp } from '../patterns/timeFormat'
import { toast } from '../patterns/toast'
import { brandNames } from '../brand'
import { useValidatedSearch } from '../useValidatedSearch'

export const Route = createFileRoute('/dashboard')({
  validateSearch: (search: Record<string, unknown>) => ({
    monitoring_numbers:
      typeof search.monitoring_numbers === 'string' ? search.monitoring_numbers : undefined,
    monitoring_set: typeof search.monitoring_set === 'string' ? search.monitoring_set : undefined,
    monitoring_finding:
      typeof search.monitoring_finding === 'string' ? search.monitoring_finding : undefined,
    monitoring_number:
      typeof search.monitoring_number === 'string' ? search.monitoring_number : undefined,
    monitoring_cursor:
      typeof search.monitoring_cursor === 'string' ? search.monitoring_cursor : undefined,
  }),
  component: DashboardRoute,
})

function DashboardRoute() {
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap, embedded } = Route.useRouteContext()
  const features = bootstrap.home ?? ALL_FEATURES
  const artifacts = routeEntryFor(bootstrap, '/artifacts')
  const opensElsewhere =
    returnPlace(readRememberedPlace(bootstrap.user.id ? String(bootstrap.user.id) : null), {
      isAdmin: bootstrap.user.is_admin,
      recentlyOpened: bootstrap.switches?.artifact_recently_opened === true,
    }) !== null
  usePrepareArtifacts(
    api,
    Boolean(
      bootstrap.user.id &&
      !embedded &&
      !bootstrap.framed &&
      features.artifacts &&
      !opensElsewhere &&
      artifacts?.spa &&
      !leavesShell(bootstrap.routes, bootstrap.route, '/artifacts', false) &&
      featureGate(bootstrap, artifacts, '/artifacts').state === 'open',
    ),
    bootstrap.switches?.artifact_space_reader,
  )
  const guidedAdd = !!bootstrap.home?.guided_add
  const column = !!bootstrap.home?.focus
  const client = useMemo(
    () =>
      homeDashboardApi(api, {
        artifacts: features.artifacts,
        agents: features.agents,
        guidedAdd,
      }),
    [api, features.artifacts, features.agents, guidedAdd],
  )
  const home = useHomeSummary(api, client, !!bootstrap.user.is_admin)
  const prewarm = bootstrap.switches?.copilot_conversation_prewarm === true
  const preparation = useMemo(() => (prewarm ? chatPreparation(api) : null), [api, prewarm])
  const remote = useMemo(
    () => ({ load: client.layout, save: client.saveLayout, clear: client.resetLayout }),
    [client],
  )
  const { layout, update } = useHomeLayout(bootstrap.user.id ?? '', remote)
  const [arranging, setArranging] = useState(false)
  useHomeEvents(api, {
    layout: column ? 'focus' : 'classic',
    enabled: Boolean(bootstrap.user.id) && !embedded && !bootstrap.framed,
    paused: arranging,
  })
  const [before, setBefore] = useState<HomeLayout | null>(null)
  const pinOrder = usePinOrderSnapshot(client)
  const [pinsBefore, setPinsBefore] = useState<string[] | undefined>(undefined)
  const startArranging = () => {
    setBefore(layout)
    setPinsBefore(column ? pinOrder.take() : undefined)
    setArranging(true)
  }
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
  const brand = brandNames(bootstrap.instance).short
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
          <CustomizeLink onClick={startArranging} />
        )
      }
      variant={column ? 'column' : undefined}
      still
      eyebrow={column ? formatTimestamp(now, { mode: 'absolute', dateOnly: true }) : undefined}
      lead={column ? undefined : <DayLead client={client} home={home} layout={layout} />}
      hero={
        bootstrap.user.can_chat !== false ? (
          <Composer
            brand={brand}
            client={client}
            summary={home.summary}
            day={daySignals(home, layout)}
            draft={draft}
            preparation={preparation}
            column={column}
          />
        ) : undefined
      }
    >
      <MonitoringHome
        api={api}
        enabled={!!bootstrap.home?.monitored_indicators}
        onAsk={onTrack}
        brand={brand}
        viewerId={bootstrap.user.id ? String(bootstrap.user.id) : undefined}
        query={{
          numbers: search.monitoring_numbers,
          finding: search.monitoring_finding,
          set: search.monitoring_set,
          number: search.monitoring_number,
          cursor: search.monitoring_cursor,
        }}
        onQuery={(patch) =>
          void navigate({
            search: (previous) => ({
              ...previous,
              ...(Object.hasOwn(patch, 'numbers') ? { monitoring_numbers: patch.numbers } : {}),
              ...(Object.hasOwn(patch, 'set') ? { monitoring_set: patch.set } : {}),
              ...(Object.hasOwn(patch, 'finding') ? { monitoring_finding: patch.finding } : {}),
              ...(Object.hasOwn(patch, 'number') ? { monitoring_number: patch.number } : {}),
              ...(Object.hasOwn(patch, 'cursor') ? { monitoring_cursor: patch.cursor } : {}),
            }),
            replace: true,
            resetScroll: false,
          })
        }
      >
        {column ? (
          <HomeColumn
            api={api}
            client={client}
            home={home}
            isAdmin={!!bootstrap.user.is_admin}
            layout={layout}
            askHref={askHref}
            editing={arranging}
            onLayout={change}
            brand={brand}
            onTrack={onTrack}
          />
        ) : (
          <HomeBlocks
            client={client}
            home={home}
            isAdmin={!!bootstrap.user.is_admin}
            layout={layout}
            onCustomize={startArranging}
            askHref={askHref}
            editing={arranging}
            onLayout={change}
            brand={brand}
            onTrack={onTrack}
            viewer={bootstrap.user.id ? String(bootstrap.user.id) : undefined}
            onAsk={
              bootstrap.user.can_chat !== false
                ? (text) => setDraft({ text, caret: text.length, at: Date.now() })
                : undefined
            }
          />
        )}
        {arranging && (
          <HomeArrangeBar
            layout={layout}
            onLayout={change}
            onReset={() => change(DEFAULT_LAYOUT)}
            onDone={() => {
              setBefore(null)
              setPinsBefore(undefined)
              setArranging(false)
            }}
            onCancel={
              column
                ? () => {
                    const sections = !!before && JSON.stringify(before) !== JSON.stringify(layout)
                    if (sections) update(before)
                    const numbers = pinOrder.putBack(pinsBefore)
                    if (sections || numbers) toast('Changes discarded', '', { id: 'home-layout' })
                    setBefore(null)
                    setPinsBefore(undefined)
                    setArranging(false)
                  }
                : undefined
            }
            features={client.features}
            numbers={{ client, brand, onTrack }}
            column={column}
            isAdmin={!!bootstrap.user.is_admin}
          />
        )}
      </MonitoringHome>
    </LandingPage>
  )
}
