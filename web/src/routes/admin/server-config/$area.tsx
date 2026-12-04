import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { useBrand } from '../../../brand'
import { BrandPreview } from '../../../features/admin-server-config/BrandPreview'
import { ThemePreview } from '../../../features/admin-server-config/ThemePreview'
import {
  aiAreaAbout,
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
  PROVIDER_LIST_SETTINGS,
  warningFor,
  HISTORY_HREF,
  navFor,
  searchIndex,
  storedIssueItems,
  toItems,
} from '../../../features/admin-server-config/model'
import { READ_ONLY_REASON } from '../../../features/admin-server-config/access'
import { AreaConnections } from '../../../features/admin-server-config/connections'
import { AiProviderList } from '../../../features/admin-server-config/aiProviders/AiProviderList'
import {
  afterGroup,
  chatModelItems,
  isChatSetting,
} from '../../../features/admin-server-config/aiProviders/chatModels'
import { redesignOn } from '../../../features/admin-server-config/aiProviders/model'
import { TransferActions } from '../../../features/admin-server-config/TransferActions'
import { useServerConfig } from '../../../features/admin-server-config/useServerConfig'
import { LoadFailed, StateView } from '../../../patterns'
import { SettingsArea } from '../../../patterns/SettingsArea'
import { ServerConfigPending } from '../../../features/admin-server-config/ServerConfigPending'

export const Route = createFileRoute('/admin/server-config/$area')({
  pendingComponent: ServerConfigPending,
  component: ServerConfigAreaRoute,
})

function ServerConfigAreaRoute() {
  const brand = useBrand()
  const { area } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const { client, settings, overview, canEdit, save, importValues, restart } = useServerConfig(api)
  const models = useQuery({
    queryKey: ['server-config', 'ai-models'],
    queryFn: () => client.aiModels('ai'),
    enabled: area === 'ai',
  })
  const chatModels = useQuery({
    queryKey: ['server-config', 'chat-models'],
    queryFn: () => client.aiModels('chat'),
    enabled: area === 'server',
  })
  const items = useMemo(() => (settings.data ? toItems(settings.data) : []), [settings.data])
  const saved = (key: string) => items.find((i) => i.key === key)?.value ?? null
  const known = !settings.data || settings.data.areas.some((a) => a.id === area)
  const providerList = area === 'ai' && !!settings.data && redesignOn(settings.data)

  return (
    <SettingsArea
      query={known ? settings : { isPending: false, isError: true }}
      header={(data) => {
        const meta = data.areas.find((a) => a.id === area)
        const summary = overview.data?.areas[area]?.summary
        const about = providerList ? aiAreaAbout(brand.full) : meta?.about
        return {
          eyebrow: 'Instance settings',
          title: meta?.name ?? area,
          subtitle: summary ? `${about ?? ''} Now: ${summary}.` : about,
        }
      }}
      nav={(data) => navFor(data, overview.data, area)}
      settings={(data) => [
        ...(area === 'server' ? storedIssueItems(data) : []),
        ...afterGroup(
          items.filter(
            (i) =>
              i.area === area &&
              i.key !== 'ai.api_key' &&
              !CARD_SETTINGS[i.key] &&
              !(providerList && (PROVIDER_LIST_SETTINGS.includes(i.key) || isChatSetting(i.key))),
          ),
          'AI provider',
          providerList ? chatModelItems(items, overview.data?.ai_chat) : [],
        ).map((i) => ({
          ...i,
          warning: i.warning ?? warningFor(overview.data, i.key),
          options:
            i.key === 'ai.model' && models.data
              ? withCurrent(
                  models.data.models.map((m) => modelOption(m.id)),
                  i.value,
                )
              : i.key === 'personal_agent.model' && chatModels.data
                ? withCurrent(
                    chatModels.data.models.map((m) => modelOption(m.id)),
                    i.value,
                  )
                : i.options,
          implicitValue:
            i.key === 'auth.providers' ? (overview.data?.signin_methods ?? null) : undefined,
        })),
      ]}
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
      notices={(data, reveal) => areaNotices(data, overview.data, area, reveal)}
      readOnly={canEdit ? undefined : READ_ONLY_REASON}
      connectionsFirst={providerList}
      connections={(data) =>
        providerList ? (
          <AiProviderList
            data={data}
            items={items}
            overview={overview}
            client={client}
            canEdit={canEdit}
            save={save}
          />
        ) : (
          <AreaConnections data={data} area={area} client={client} api={api} canEdit={canEdit} />
        )
      }
      restart={restart}
      historyHref={`${HISTORY_HREF}?area=${area}`}
      search={{ index: (d) => searchIndex(d, overview.data), synonyms: SYNONYMS, answers }}
      inUse={(item, view) => inUse(item.key, view)}
      consequence={consequence}
      groupNote={(group) => groupNote(group, saved)}
      actions={() =>
        area === 'server' ? (
          <TransferActions
            items={items}
            instanceName={bootstrap.instance.name ?? ''}
            canImport={canEdit}
            onImport={importValues}
          />
        ) : undefined
      }
      onSave={save}
      loading="Loading settings…"
      failed={
        known ? (
          <LoadFailed what="the settings" query={settings} />
        ) : (
          <StateView state="not_found" message="There's no such settings area." />
        )
      }
    />
  )
}

function withCurrent(options: ReturnType<typeof modelOption>[], value: unknown) {
  return typeof value === 'string' && value && !options.some((o) => o.value === value)
    ? [...options, modelOption(value)]
    : options
}
