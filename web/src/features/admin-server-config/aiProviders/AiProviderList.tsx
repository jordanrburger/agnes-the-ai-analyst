import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { AppLink } from '../../../patterns/AppLink'
import { ConfirmAction } from '../../../patterns/ConfirmAction'
import { ConnectionCard } from '../../../patterns/ConnectionCard'
import { SectionCard } from '../../../patterns/SectionCard'
import type { SettingsChange, SettingItem } from '../../../patterns/settingsParts'
import { StateView } from '../../../patterns/StateView'
import { toast } from '../../../patterns/toast'
import type { OverviewResponse, ServerConfigApi, SettingsResponse } from '../api'
import { AiKeyConnection } from '../connections/ai'
import { NamedProviderCards, namedProviders } from '../connections/namedProviders'
import { ConnectionTestsProvider, EditProvider } from '../connections/shared'
import { OWN_WORK_MODEL } from '../copy'
import { areaHref } from '../model'
import { isChatSetting } from './chatModels'
import { ProviderDialog, type DialogTarget } from './ProviderDialog'
import {
  isOn,
  lockOf,
  providersChange,
  refusalOf,
  ROUTING_SWITCH,
  usesText,
  withoutProvider,
  type ProviderRow,
  type ProviderUse,
} from './model'

type Save = (changes: SettingsChange[], confirmations: string[]) => Promise<string>

interface Query {
  data?: OverviewResponse
  isError: boolean
  isPending: boolean
  refetch: () => unknown
}

const CHAT_KEY_HREF = areaHref('chat', 'card:chat-section')

function UsedBy({ uses }: { uses: ProviderUse[] }): ReactNode {
  if (!uses.length) return 'Nothing yet'
  return uses.map((use, i) => (
    <span key={`${use.kind}:${use.label}`}>
      {i > 0 && ', '}
      {use.setting ? (
        <AppLink href={areaHref(areaOf(use.setting), use.setting)}>{use.label}</AppLink>
      ) : (
        use.label
      )}
    </span>
  ))
}

function areaOf(setting: string): string {
  if (setting.startsWith('chat.') && !isChatSetting(setting)) return 'chat'
  return 'ai'
}

function modelsText(row: ProviderRow): string {
  return row.models.length ? row.models.join(', ') : `Set in “${OWN_WORK_MODEL.label}” below`
}

function ChatProviderCard({ row }: { row: ProviderRow }) {
  const status =
    row.key === 'missing'
      ? { tone: 'bad' as const, text: 'Not set up' }
      : { tone: 'off' as const, text: row.key === 'not_needed' ? 'No key needed' : 'Key saved' }
  return (
    <ConnectionCard
      id="card-ai-chat-provider"
      title="Chat’s provider"
      about={`${row.kind_label}. ${usesText(row.uses)} Chat has its own provider and key.`}
      status={status}
      actions={
        <Button variant="secondary" size="small" asChild>
          <AppLink href={CHAT_KEY_HREF}>Chat settings</AppLink>
        </Button>
      }
    />
  )
}

export function AiProviderList({
  data,
  items,
  overview,
  client,
  canEdit,
  save,
}: {
  data: SettingsResponse
  items: SettingItem[]
  overview: Query
  client: ServerConfigApi
  canEdit: boolean
  save: Save
}) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<DialogTarget | null>(null)
  const [removing, setRemoving] = useState<ProviderRow | null>(null)
  const [removeBusy, setRemoveBusy] = useState(false)
  const [removeError, setRemoveError] = useState<string | undefined>()
  const routing = isOn(data, ROUTING_SWITCH)
  const namedLock = lockOf(items, 'ai.providers')
  const rows = overview.data?.ai_providers ?? null

  const remove = async (row: ProviderRow) => {
    const name = row.name ?? ''
    setRemoveBusy(true)
    setRemoveError(undefined)
    try {
      await save(providersChange(items, withoutProvider(data, name)), [])
    } catch (err) {
      setRemoveBusy(false)
      setRemoveError(refusalOf(err, `Agnes couldn’t remove ${name}. Try again.`).text)
      return
    }
    let keyLeft = false
    if (row.key === 'stored')
      try {
        await client.removeProviderKey(name)
      } catch {
        keyLeft = true
      }
    await queryClient.invalidateQueries({ queryKey: ['server-config'] })
    setRemoveBusy(false)
    setRemoving(null)
    if (keyLeft)
      toast.error(
        `Removed ${name}, but its saved key couldn’t be deleted. Tell whoever runs the server, so the key doesn’t stay stored.`,
      )
    else toast.success(`Removed ${name}.`)
  }

  const add = canEdit ? (
    <Button
      type="button"
      variant="secondary"
      size="small"
      disabled={!routing || !!namedLock}
      disabledReason={
        routing ? namedLock : 'Turn on “Route AI calls by task” under Advanced settings first.'
      }
      onClick={() => setEditing({ main: false, name: null })}
    >
      Add provider
    </Button>
  ) : undefined

  let body: ReactNode
  if (overview.isPending) body = <StateView state="loading" message="Loading AI providers…" />
  else if (!rows)
    body = (
      <StateView
        state="failed"
        message="Couldn’t load the AI providers."
        action={
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => void overview.refetch()}
          >
            Try again
          </Button>
        }
      />
    )
  else {
    const main = rows.find((r) => r.role === 'main')
    const chat = rows.find((r) => r.role === 'chat')
    const byName = new Map(rows.filter((r) => r.role === 'named').map((r) => [r.name ?? '', r]))
    body = (
      <EditProvider value={canEdit}>
        <ConnectionTestsProvider client={client}>
          {main && (
            <div className="connection-group">
              <AiKeyConnection
                data={data}
                client={client}
                overrides={{
                  title: 'Main provider',
                  about: `${main.kind_label}. ${usesText(main.uses)}`,
                  facts: [
                    { label: 'Models', value: modelsText(main) },
                    { label: 'Used by', value: <UsedBy uses={main.uses} /> },
                  ],
                  actions: canEdit ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      onClick={() => setEditing({ main: true })}
                    >
                      Edit
                    </Button>
                  ) : undefined,
                }}
              />
            </div>
          )}
          {byName.size > 0 && (
            <div className="connection-group">
              <NamedProviderCards
                providers={namedProviders(data).filter((p) => byName.has(p.name))}
                client={client}
                overrides={(p) => {
                  const row = byName.get(p.name)
                  return {
                    about: `${row?.kind_label ?? p.kind}. ${usesText(row?.uses ?? [])}`,
                    facts: [
                      { label: 'Models', value: p.models.join(', ') },
                      { label: 'Used by', value: <UsedBy uses={row?.uses ?? []} /> },
                    ],
                    actions: canEdit ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="small"
                        disabled={!!namedLock}
                        disabledReason={namedLock}
                        onClick={() => setEditing({ main: false, name: p.name })}
                      >
                        Edit
                      </Button>
                    ) : undefined,
                    footer:
                      canEdit && row ? (
                        <Button
                          type="button"
                          variant="danger"
                          size="small"
                          disabled={!!namedLock || row.uses.length > 0}
                          disabledReason={
                            namedLock ??
                            (row.uses.length > 0
                              ? `Still used by ${row.uses.map((u) => u.label).join(', ')}. Change those settings first.`
                              : undefined)
                          }
                          onClick={() => {
                            setRemoveError(undefined)
                            setRemoving(row)
                          }}
                        >
                          Remove provider…
                        </Button>
                      ) : undefined,
                  }
                }}
              />
            </div>
          )}
          {chat && (
            <div className="connection-group">
              <ChatProviderCard row={chat} />
            </div>
          )}
        </ConnectionTestsProvider>
      </EditProvider>
    )
  }

  return (
    <SectionCard
      id="connections"
      title="AI providers"
      meta="Every service Agnes sends AI calls to"
      actions={add}
    >
      {body}
      {editing && (
        <ProviderDialog
          target={editing}
          data={data}
          items={items}
          client={client}
          save={save}
          onClose={() => setEditing(null)}
        />
      )}
      <ConfirmAction
        open={removing !== null}
        title={`Remove ${removing?.name ?? 'this provider'}?`}
        body={`Agnes stops sending calls to ${removing?.name ?? 'it'}${removing?.key === 'stored' ? ' and deletes its saved key' : ''}. If an agent still runs on one of its models, Agnes keeps the provider and says so.`}
        confirmLabel="Remove provider"
        busyLabel="Removing…"
        busy={removeBusy}
        error={removeError}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && void remove(removing)}
      />
    </SectionCard>
  )
}
