import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { Note, StateView, builderErrorText, type BuilderShellContent } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { usePluginsDestination } from '../library-classic/switch'
import { linkedAppsApi } from './api'
import { AppsSection } from './AppsSection'
import { GroupPicker } from './GroupPicker'
import { toServer } from './lister'
import { readApps, type FetchState } from './model'
import { Preview } from './Preview'
import { ServerSection } from './ServerSection'
import { pluralize } from '../../patterns/pluralize'

function blockedReason(
  serverId: string | null,
  busy: boolean,
  fetch: FetchState,
  chosenApps: number,
  chosenGroups: number,
) {
  if (!serverId) return 'Choose a server first.'
  if (busy) return 'The app list is still being read.'
  if (fetch.kind !== 'read' || chosenApps === 0)
    return 'Read the app list and leave at least one app on.'
  if (chosenGroups === 0) return 'Add a group — the apps reach nobody until you do.'
  return null
}

export function useLinkedApps(api: ApiClient, initialSource?: string) {
  const client = useMemo(() => linkedAppsApi(api), [api])
  const servers = useQuery({
    queryKey: ['linked-apps', 'servers'],
    queryFn: async () => {
      const summaries = await client.sources()
      const details = await Promise.allSettled(
        summaries.map((summary) => client.source(summary.id)),
      )
      return summaries.flatMap((summary, index) => {
        const detail = details[index]
        return detail?.status === 'fulfilled' ? [toServer(summary, detail.value.tools ?? [])] : []
      })
    },
  })
  const groups = useQuery({ queryKey: ['linked-apps', 'groups'], queryFn: () => client.groups() })

  const appsPage = usePluginsDestination()
  const [serverId, setServerId] = useState<string | null>(initialSource ?? null)
  const [seenSource, setSeenSource] = useState(initialSource)
  const [fetch, setFetch] = useState<FetchState>({ kind: 'idle' })
  const [draining, setDraining] = useState(false)
  const [chosenApps, setChosenApps] = useState<Set<string>>(new Set())
  const [chosenGroups, setChosenGroups] = useState<Set<string>>(new Set())
  const [toolPick, setToolPick] = useState<string | null>(null)
  const [mapDraft, setMapDraft] = useState<Record<string, string>>({})
  const [mapSaving, setMapSaving] = useState(false)
  const [mapError, setMapError] = useState<string | null>(null)
  const [publishing, setPublishing] = useState(false)
  const [publishError, setPublishError] = useState<string | null>(null)
  const gen = useRef(0)
  const inflight = useRef<Promise<unknown> | null>(null)

  const server = servers.data?.find((candidate) => candidate.id === serverId)
  const candidates = server?.listerCandidates ?? []
  const stalePick = toolPick !== null && !candidates.some((tool) => tool.id === toolPick)
  const toolId = stalePick ? toolPick : (toolPick ?? server?.listerToolId ?? null)
  const busy = draining || fetch.kind === 'fetching' || mapSaving

  async function read(id: string, tool: string) {
    const known = new Set(fetch.kind === 'read' ? fetch.result.apps.map((app) => app.slug) : [])
    const my = ++gen.current
    if (inflight.current) {
      setDraining(true)
      await inflight.current.catch(() => {})
      if (my !== gen.current) return
      setDraining(false)
    }
    setFetch({ kind: 'fetching' })
    const pending = readApps(client, id, tool)
    inflight.current = pending
    try {
      const result = await pending
      if (my === gen.current) {
        setFetch({ kind: 'read', result })
        setChosenApps(
          (previous) =>
            new Set(
              result.apps
                .map((app) => app.slug)
                .filter((slug) => !known.has(slug) || previous.has(slug)),
            ),
        )
        setMapDraft(result.map)
      }
    } catch (error) {
      if (my === gen.current) setFetch({ kind: 'error', message: builderErrorText(error) })
    } finally {
      if (inflight.current === pending) inflight.current = null
    }
  }

  function choose(id: string | null) {
    gen.current += 1
    setServerId(id)
    setFetch({ kind: 'idle' })
    setDraining(false)
    setChosenApps(new Set())
    setToolPick(null)
    setMapDraft({})
    setMapError(null)
    setPublishError(null)
  }

  if (initialSource !== seenSource) {
    setSeenSource(initialSource)
    choose(initialSource ?? null)
  }

  function pickTool(id: string) {
    gen.current += 1
    setToolPick(id)
    setFetch({ kind: 'idle' })
    setDraining(false)
    setChosenApps(new Set())
    setMapDraft({})
    setMapError(null)
  }

  async function saveMap() {
    if (!serverId || !toolId) return
    setMapSaving(true)
    setMapError(null)
    const entries = Object.entries(mapDraft).filter(([, column]) => column)
    const my = gen.current
    try {
      await client.setProjectionMap(toolId, entries.length ? Object.fromEntries(entries) : null)
    } catch (error) {
      setMapSaving(false)
      if (my === gen.current) setMapError(builderErrorText(error))
      return
    }
    setMapSaving(false)
    if (my === gen.current) await read(serverId, toolId)
  }

  const readResult = fetch.kind === 'read' ? fetch.result : null
  const onApps = readResult ? readResult.apps.filter((app) => chosenApps.has(app.slug)) : []
  const pickedGroups = (groups.data ?? []).filter((group) => chosenGroups.has(group.id))

  async function publish() {
    setPublishing(true)
    setPublishError(null)
    const failures: string[] = []
    for (const app of onApps)
      for (const group of pickedGroups) {
        try {
          await client.grant(group.id, app.slug)
        } catch (error) {
          if (error instanceof ApiError && error.status === 409) continue
          failures.push(
            `${app.name} → ${group.display_name || group.name}: ${builderErrorText(error)}`,
          )
        }
      }
    if (failures.length > 0) {
      setPublishError(`These grants did not land: ${failures.join('; ')}`)
      setPublishing(false)
      return
    }
    window.location.assign(appsPage ? '/apps' : '/library?section=data_app')
  }

  const reason = blockedReason(serverId, busy, fetch, onApps.length, pickedGroups.length)

  const groupsBody = () => {
    if (groups.isError)
      return (
        <Note tone="warn" action={{ label: 'Try again', onClick: () => void groups.refetch() }}>
          Could not read the groups.
        </Note>
      )
    if (!groups.data) return <StateView state="loading" message="Reading the groups" />
    return (
      <>
        <GroupPicker
          groups={groups.data}
          chosen={chosenGroups}
          disabled={publishing}
          onChange={setChosenGroups}
        />
        {chosenGroups.size === 0 && (
          <Note tone="neutral" heading="Nobody yet.">
            Until you grant a group, the apps are cataloged and invisible — which is the safe state
            to stop in if you are not sure.
          </Note>
        )}
      </>
    )
  }

  const config = (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <ServerSection
        servers={servers.data}
        failed={servers.isError}
        onRetry={() => void servers.refetch()}
        chosenId={serverId}
        pending={publishing}
        onChoose={choose}
      />
      <AppsSection
        server={server}
        fetch={fetch}
        draining={draining}
        toolId={toolId}
        stalePick={stalePick}
        onToolPick={pickTool}
        onRead={() => serverId && toolId && void read(serverId, toolId)}
        chosen={chosenApps}
        onChosen={setChosenApps}
        mapDraft={mapDraft}
        onMapDraft={setMapDraft}
        mapSaving={mapSaving}
        mapError={mapError}
        onSaveMap={() => void saveMap()}
        pending={publishing}
        appsPage={appsPage}
      />
      <BuilderSection
        number={3}
        title="Access"
        summary={chosenGroups.size > 0 ? pluralize(chosenGroups.size, 'group') : 'nobody'}
      >
        <p className="tw:m-0">
          {appsPage
            ? 'Everyone in a granted group sees these apps on their Apps page.'
            : 'Everyone in a granted group sees these apps in their Library.'}
        </p>
        {groupsBody()}
      </BuilderSection>
      {publishError && <Note tone="warn">{publishError}</Note>}
    </div>
  )

  const shell: BuilderShellContent = {
    config,
    configLabel: 'Configuration',
    configHint: 'which server, which apps, and who gets them',
    preview: {
      label: appsPage ? 'On the Apps page' : 'In the Library',
      hint: 'what the groups you chose will see',
      children: (
        <Preview
          server={server}
          fetch={fetch}
          draining={draining}
          chosen={chosenApps}
          groups={pickedGroups}
          appsPage={appsPage}
        />
      ),
    },
  }

  const primaryAction = (
    <span className="tw:flex tw:items-center tw:gap-2">
      {reason && <span className="tw:text-xs tw:text-muted-foreground">{reason}</span>}
      <Button
        variant="primary"
        disabled={publishing}
        disabledReason={reason ?? undefined}
        onClick={() => void publish()}
      >
        {publishing ? 'Publishing…' : appsPage ? 'Publish to Apps' : 'Publish to the Library'}
      </Button>
    </span>
  )

  return { shell, primaryAction }
}
