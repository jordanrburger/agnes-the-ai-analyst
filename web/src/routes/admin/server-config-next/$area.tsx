import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { BrandPreview } from '../../../features/admin-server-config/BrandPreview'
import { ThemePreview } from '../../../features/admin-server-config/ThemePreview'
import {
  answers,
  consequence,
  groupNote,
  inUse,
  modelOption,
  SYNONYMS,
} from '../../../features/admin-server-config/copy'
import {
  areaNotices,
  CARD_SETTINGS,
  warningFor,
  historyEntries,
  navFor,
  searchIndex,
  toItems,
} from '../../../features/admin-server-config/model'
import { AreaConnections } from '../../../features/admin-server-config/connections'
import { TransferActions } from '../../../features/admin-server-config/TransferActions'
import { useServerConfig } from '../../../features/admin-server-config/useServerConfig'
import { StateView } from '../../../patterns'
import { SettingsArea } from '../../../patterns/SettingsArea'

export const Route = createFileRoute('/admin/server-config-next/$area')({
  component: ServerConfigAreaRoute,
})

function ServerConfigAreaRoute() {
  const { area } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const { client, settings, overview, save, importValues, restart } = useServerConfig(api)
  const models = useQuery({
    queryKey: ['server-config', 'ai-models'],
    queryFn: client.aiModels,
    enabled: area === 'ai',
  })
  const items = useMemo(() => (settings.data ? toItems(settings.data) : []), [settings.data])
  const saved = (key: string) => items.find((i) => i.key === key)?.value ?? null
  const known = !settings.data || settings.data.areas.some((a) => a.id === area)

  return (
    <SettingsArea
      query={known ? settings : { isPending: false, isError: true }}
      header={(data) => {
        const meta = data.areas.find((a) => a.id === area)
        const summary = overview.data?.areas[area]?.summary
        return {
          eyebrow: 'Server config',
          title: meta?.name ?? area,
          subtitle: summary ? `${meta?.about ?? ''} Now: ${summary}.` : meta?.about,
        }
      }}
      nav={(data) => navFor(data, overview.data, area)}
      settings={() =>
        items
          // The AI key and the settings edited in a connection card live only in that card.
          .filter((i) => i.area === area && i.key !== 'ai.api_key' && !CARD_SETTINGS[i.key])
          .map((i) => ({
            ...i,
            warning: i.warning ?? warningFor(overview.data, i.key),
            options:
              i.key === 'ai.model' && models.data
                ? withCurrent(
                    models.data.models.map((m) => modelOption(m.id)),
                    i.value,
                  )
                : i.options,
            implicitValue:
              i.key === 'auth.providers' ? (overview.data?.signin_methods ?? null) : undefined,
          }))
      }
      preview={
        area === 'look'
          ? (_, view) => (
              <>
                <ThemePreview view={view} saved={saved('instance.theme')} />
                <BrandPreview view={view} />
              </>
            )
          : undefined
      }
      notices={() => areaNotices(overview.data, area)}
      connections={(data) => <AreaConnections data={data} area={area} client={client} api={api} />}
      restart={restart}
      history={async () => historyEntries(settings.data!, await client.history(area)) ?? []}
      search={{ index: searchIndex, synonyms: SYNONYMS, answers }}
      inUse={(item, view) => inUse(item.key, view)}
      consequence={consequence}
      groupNote={(group) => groupNote(group, saved)}
      actions={() =>
        area === 'server' ? (
          <TransferActions
            items={items}
            instanceName={bootstrap.instance.name ?? ''}
            onImport={importValues}
          />
        ) : undefined
      }
      onSave={save}
      loading={<StateView state="loading" message="Loading settings…" />}
      failed={
        <StateView
          state="failed"
          message={known ? 'Failed to load settings' : "There's no such settings area."}
        />
      }
    />
  )
}

/** The model in use stays nameable (in the review, for example) even when the list omits it. */
function withCurrent(options: ReturnType<typeof modelOption>[], value: unknown) {
  return typeof value === 'string' && value && !options.some((o) => o.value === value)
    ? [...options, modelOption(value)]
    : options
}
