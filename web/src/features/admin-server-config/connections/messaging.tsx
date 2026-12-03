import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import { currentBrand, useBrand } from '../../../brand'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { AppLink, settingAnchor } from '../../../patterns/settingsParts'
import { Timestamp } from '../../../patterns/Timestamp'
import { copyText } from '../../../patterns/useCopy'
import {
  fingerprint,
  Loading,
  TrackedConnectionCard,
  valueOf,
  type ConnectionModule,
} from './shared'

interface SecretRow {
  name: string
  source: string
  has_value: boolean
  usable?: boolean
}

interface ServiceState {
  secrets: SecretRow[]
  minLength?: number
  settings?: { name: string; source: string }[]
  manifests?: { http: string; socket: string }
  endpoint?: string
  facts?: { label: string; value: ReactNode }[]
  optional?: string[]
  problem?: string
}

interface SecretSpec {
  name: string
  label: string
  required: boolean
}

interface ServiceSpec {
  cardId: string
  title: string
  about: string
  queryKey: string
  what: string
  secrets: SecretSpec[]
  intro: ReactNode
  envName: (name: string) => string
  envLocks: boolean
  settingFields?: { section: string; labels: Record<string, string> }
  load: () => Promise<ServiceState>
  put: (name: string, value: string) => Promise<string>
  remove: (name: string) => Promise<void>
}

const VAULT_MISSING =
  "This server has no vault key, so secrets can't be stored. Ask whoever runs it to set AGNES_VAULT_KEY."

function friendly(err: unknown): Error {
  if (err instanceof ApiError) {
    if (err.status === 409) return new Error(VAULT_MISSING)
    return new Error(err.message.replace(/^[a-z_]+:\s*/, ''))
  }
  return err instanceof Error ? err : new Error(String(err))
}

const needsPostgres = (err: unknown) =>
  err instanceof ApiError && /postgres/i.test(`${err.message} ${JSON.stringify(err.detail ?? '')}`)

const JIRA_FIELD: Record<string, string> = {
  domain: 'Jira address',
  email: 'Jira account email',
  cloud_id: 'Jira cloud ID',
  project: 'Jira project',
}

const SOURCE_WORDS: Record<string, string> = {
  config: 'The instance settings file',
  env: 'The server environment (older setup)',
  vault: 'The server vault',
  unset: 'Not set',
}

function serviceStatus(
  rows: SecretRow[],
  specs: SecretSpec[],
  minLength?: number,
): { tone: ConnectionTone; text: string } {
  const rowOf = (spec: SecretSpec) => rows.find((r) => r.name === spec.name)
  const broken = specs.find((s) => {
    const r = rowOf(s)
    return r && r.has_value && r.usable === false
  })
  if (broken) {
    const r = rowOf(broken)
    if (r?.source === 'env')
      return {
        tone: 'warn',
        text: minLength
          ? `${broken.label} is too short (under ${minLength} characters)`
          : `${broken.label} can't be used`,
      }
    return { tone: 'warn', text: `${broken.label} is saved but can't be read` }
  }
  const saved = specs.filter((s) => rowOf(s)?.has_value)
  const missing = specs.filter((s) => s.required && !rowOf(s)?.has_value)
  if (!saved.length) return { tone: 'off', text: 'Not set up' }
  if (missing.length)
    return {
      tone: 'warn',
      text: `Missing the ${missing.map((s) => s.label.toLowerCase()).join(' and the ')}`,
    }
  return { tone: 'off', text: 'Key saved, not tested' }
}

function CopyButton({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState<boolean | null>(null)
  return (
    <Button
      variant="secondary"
      size="small"
      onClick={() => {
        void copyText(text, { copied: null, failed: null }).then(setCopied)
      }}
    >
      {copied === true ? 'Copied' : copied === false ? "Couldn't copy, try again" : label}
    </Button>
  )
}

function ServiceCards({ service }: { service: ServiceSpec }) {
  const queryClient = useQueryClient()
  const queryKey = ['server-config', service.queryKey]
  const state = useQuery({ queryKey, queryFn: service.load })
  if (state.isError && needsPostgres(state.error))
    return (
      <p className="settings__hint">
        {service.what} are available on servers that use the Postgres database.
      </p>
    )
  if (!state.data)
    return (
      <Loading
        failed={state.isError}
        what={service.what.toLowerCase()}
        onRetry={() => void state.refetch()}
      />
    )
  const { secrets, minLength, settings, manifests, endpoint, facts, optional, problem } = state.data
  const specs = service.secrets.map((s) =>
    optional?.includes(s.name) ? { ...s, required: false } : s,
  )
  const fields = service.settingFields
  const settingLabel = (name: string) =>
    fields?.labels[name] ?? `${service.title} ${name.replace(/_/g, ' ')}`
  const allFacts = [
    ...(facts ?? []),
    ...(fields && settings
      ? settings.map((s) => ({
          label: settingLabel(s.name),
          value: (
            <>
              {SOURCE_WORDS[s.source] ?? s.source} ·{' '}
              <AppLink
                href={`/admin/server-config/integrations#${settingAnchor(`${fields.section}.${s.name}`)}`}
                aria-label={`Change ${settingLabel(s.name)}`}
              >
                Change
              </AppLink>
            </>
          ),
        }))
      : []),
  ]
  const refresh = () => queryClient.invalidateQueries({ queryKey })
  const rowOf = (spec: SecretSpec): SecretRow =>
    secrets.find((r) => r.name === spec.name) ?? {
      name: spec.name,
      source: 'unset',
      has_value: false,
    }
  const notes: ReactNode[] = [service.intro]
  if (manifests)
    notes.push(
      <span className="tw:flex tw:flex-wrap tw:gap-2">
        <CopyButton label="Copy manifest (public address)" text={manifests.http} />
        <CopyButton label="Copy manifest (Socket Mode)" text={manifests.socket} />
      </span>,
    )
  if (endpoint)
    notes.push(
      <span className="tw:flex tw:flex-wrap tw:gap-2">
        <CopyButton label="Copy messaging endpoint" text={endpoint} />
      </span>,
    )
  if (!service.envLocks && service.secrets.some((s) => rowOf(s).source === 'env'))
    notes.push(
      'A key still set the older way, in the server environment, is replaced by one saved here.',
    )
  return (
    <TrackedConnectionCard
      id={`card-${service.cardId}`}
      ready={false}
      title={service.title}
      about={service.about}
      status={problem ? { tone: 'warn', text: problem } : serviceStatus(secrets, specs, minLength)}
      statusNote="can't be tested from here"
      note={notes.map((n, i) => (
        <p key={i}>{n}</p>
      ))}
      facts={allFacts.length ? allFacts : undefined}
      keyFields={specs.map((spec) => {
        const row = rowOf(spec)
        const locked = service.envLocks && row.source === 'env'
        return {
          label: spec.label,
          stored: row.has_value,
          placeholder: row.has_value ? 'Paste a new value to replace it' : 'Paste the value',
          hint: spec.required ? undefined : 'Optional.',
          lockedReason: locked
            ? `Set on the server (${service.envName(spec.name)}). Ask whoever runs it to change it.`
            : undefined,
          validate: minLength
            ? (v: string) =>
                v.length < minLength
                  ? `Must be at least ${minLength} characters, or it is treated as not set.`
                  : undefined
            : undefined,
          onSave: async (value: string) => {
            try {
              return await service.put(spec.name, value)
            } catch (err) {
              throw friendly(err)
            } finally {
              await refresh()
            }
          },
          onRemove:
            row.source === 'vault'
              ? async () => {
                  try {
                    await service.remove(spec.name)
                  } catch (err) {
                    throw friendly(err)
                  } finally {
                    await refresh()
                  }
                  return 'Removed.'
                }
              : undefined,
          removeNote: `${service.title} stops working until a new value is saved.`,
        }
      })}
    />
  )
}

const SAVED = 'Saved. It is used from the next request.'

function slackService(api: ApiClient): ServiceSpec {
  return {
    cardId: 'slack-secrets-section',
    title: 'Slack bot',
    about: `Lets the ${currentBrand().full} bot post and read in your company's Slack.`,
    queryKey: 'slack-secrets',
    what: 'Slack settings',
    envLocks: true,
    envName: (name) => name,
    intro:
      "Create the Slack app from a manifest below (it already has this server's address filled in), then paste its tokens here. The bot needs the bot token and the signing secret. The app token is only for Socket Mode, for servers without a public web address.",
    secrets: [
      {
        name: 'SLACK_BOT_TOKEN',
        label: 'Bot token',
        required: true,
      },
      {
        name: 'SLACK_SIGNING_SECRET',
        label: 'Signing secret',
        required: true,
      },
      {
        name: 'SLACK_APP_TOKEN',
        label: 'App token',
        required: false,
      },
    ],
    load: async () => {
      const data = await unwrap(api.GET('/api/admin/slack-secrets'))
      return {
        secrets: data.secrets,
        manifests: { http: data.manifest_http, socket: data.manifest_socket },
      }
    },
    put: async (name, value) => {
      await unwrap(
        api.PUT('/api/admin/slack-secrets/{name}', { params: { path: { name } }, body: { value } }),
      )
      return SAVED
    },
    remove: async (name) => {
      await unwrap(api.DELETE('/api/admin/slack-secrets/{name}', { params: { path: { name } } }))
    },
  }
}

function jiraService(api: ApiClient): ServiceSpec {
  const names: Record<string, string> = {
    api_token: 'JIRA_API_TOKEN',
    webhook_secret: 'JIRA_WEBHOOK_SECRET',
  }
  return {
    cardId: 'jira-secrets-section',
    title: 'Jira',
    about: `Lets ${currentBrand().full} read issues from your Jira and check its updates.`,
    queryKey: 'jira-secrets',
    what: 'Jira settings',
    envLocks: false,
    envName: (name) => names[name] ?? name,
    settingFields: { section: 'jira', labels: JIRA_FIELD },
    intro:
      'A key saved here wins over the older server settings, which are only read while nothing is saved here. The list below shows where each Jira setting comes from.',
    secrets: [
      {
        name: 'api_token',
        label: 'API token',
        required: true,
      },
      {
        name: 'webhook_secret',
        label: 'Webhook secret',
        required: true,
      },
    ],
    load: async () => {
      const r = await unwrap(api.GET('/api/admin/jira-secrets'))
      return { secrets: r.secrets, settings: r.settings }
    },
    put: async (name, value) => {
      await unwrap(
        api.PUT('/api/admin/jira-secrets/{name}', { params: { path: { name } }, body: { value } }),
      )
      return SAVED
    },
    remove: async (name) => {
      await unwrap(api.DELETE('/api/admin/jira-secrets/{name}', { params: { path: { name } } }))
    },
  }
}

const TEAMS_FIELD: Record<string, string> = {
  app_id: 'Teams app ID',
  tenant_id: 'Teams tenant ID',
}

function teamsService(api: ApiClient): ServiceSpec {
  return {
    cardId: 'teams-secrets-section',
    title: 'Microsoft Teams bot',
    about: `Connects your Microsoft Teams bot to ${currentBrand().full}. People chat with the bot in a 1:1 Teams chat once they have linked their Teams account.`,
    queryKey: 'teams-secrets',
    what: 'Teams settings',
    envLocks: false,
    envName: (name) => name,
    settingFields: { section: 'teams', labels: TEAMS_FIELD },
    intro:
      "In the Azure portal, create an Azure Bot in your Microsoft tenant and set its messaging endpoint to this server's address below. Save the bot's client secret here as the app password, and fill in the app ID, tenant ID and app type in the settings.",
    secrets: [
      {
        name: 'app_password',
        label: 'App password',
        required: true,
      },
    ],
    load: async () => {
      const r = await unwrap(api.GET('/api/admin/teams-secrets'))
      return { secrets: r.secrets, settings: r.settings, endpoint: r.messaging_endpoint }
    },
    put: async (name, value) => {
      await unwrap(
        api.PUT('/api/admin/teams-secrets/{name}', { params: { path: { name } }, body: { value } }),
      )
      return SAVED
    },
    remove: async (name) => {
      await unwrap(api.DELETE('/api/admin/teams-secrets/{name}', { params: { path: { name } } }))
    },
  }
}

function keyError(err: unknown): Error {
  if (err instanceof ApiError && err.detail && typeof err.detail === 'object') {
    const message = (err.detail as { message?: unknown }).message
    if (typeof message === 'string' && message) return new Error(message)
  }
  return friendly(err)
}

function GoogleChatCard({ api }: { api: ApiClient }) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const queryKey = ['server-config', 'google-chat']
  const state = useQuery({ queryKey, queryFn: () => unwrap(api.GET('/api/admin/google-chat')) })
  if (!state.data)
    return (
      <Loading
        failed={state.isError}
        what="Google Chat settings"
        onRetry={() => void state.refetch()}
      />
    )
  const { has_key, usable, client_email, key_id } = state.data
  const refresh = () => queryClient.invalidateQueries({ queryKey })
  const status: { tone: ConnectionTone; text: string } = !has_key
    ? { tone: 'off', text: 'Not set up' }
    : usable
      ? { tone: 'off', text: 'Key saved, not tested' }
      : { tone: 'warn', text: "Service account key is saved but can't be read" }
  const stopped = 'Google Chat messages stop until a new key is saved.'
  return (
    <TrackedConnectionCard
      id="card-google-chat-section"
      ready={has_key && usable}
      config={fingerprint(has_key, usable, client_email, key_id)}
      title="Google Chat"
      about={`Sends people direct messages in Google Chat as your organization's ${brand.full} Chat app. Replies are not read.`}
      status={status}
      note={
        <p>
          Create the Chat app and its service account in Google Cloud and install the app in the
          Google Admin console, then paste the service account&apos;s JSON key file here.{' '}
          <AppLink href="/documentation/admin-google-chat">Setup guide</AppLink>
        </p>
      }
      facts={client_email ? [{ label: 'Service account', value: client_email }] : undefined}
      keyField={{
        label: 'Service account key',
        stored: has_key,
        multiline: true,
        placeholder: 'Paste the JSON key file from Google Cloud',
        hint: 'Saving or replacing the key sends you a test message in Google Chat.',
        validate: (v) => {
          try {
            const parsed = JSON.parse(v) as { type?: unknown }
            return parsed && parsed.type === 'service_account'
              ? undefined
              : "That isn't a service account key. Paste the whole JSON file you downloaded from Google Cloud."
          } catch {
            return "That isn't a JSON key file. Paste the whole file you downloaded from Google Cloud."
          }
        },
        onSave: async (value) => {
          try {
            await unwrap(api.PUT('/api/admin/google-chat/service-account-key', { body: { value } }))
          } catch (err) {
            throw keyError(err)
          } finally {
            await refresh()
          }
          return 'Saved. Sending you a test message…'
        },
        onRemove: has_key
          ? async () => {
              try {
                await unwrap(api.DELETE('/api/admin/google-chat/service-account-key'))
              } catch (err) {
                throw keyError(err)
              } finally {
                await refresh()
              }
              return `Removed. ${stopped}`
            }
          : undefined,
        removeNote: stopped,
      }}
      test={{
        label: 'Send a test message',
        blockedReason: has_key ? undefined : 'Save the service account key first.',
        run: async () => {
          const r = await unwrap(
            api.POST('/api/admin/google-chat/test', { body: { rebind: false } }),
          )
          if (r.status === 'sent')
            return { ok: true, text: r.detail || 'Sent. Check your Google Chat.' }
          return { ok: false, text: `Not sent (${r.reason}).${r.detail ? ` ${r.detail}` : ''}` }
        },
      }}
    />
  )
}

function supportService(api: ApiClient): ServiceSpec {
  return {
    cardId: 'support-secrets-section',
    title: 'Support mirror',
    about: 'Shares issue reports with the support tracker, with a secret for each direction.',
    queryKey: 'support-secrets',
    what: 'Support mirror settings',
    envLocks: true,
    envName: (name) => name,
    intro:
      'The issue-report mirror uses two shared secrets, one for each direction. Each must be long enough to be safe; that is checked when you save. To move a secret off the server environment without a gap, ask whoever runs the server to stage the new value first.',
    secrets: [
      {
        name: 'AGNES_SUPPORT_INTAKE_SECRET',
        label: 'Intake secret',
        required: true,
      },
      {
        name: 'AGNES_SUPPORT_PUSH_SECRET',
        label: 'Push secret',
        required: true,
      },
    ],
    load: async () => {
      const r = await unwrap(api.GET('/api/admin/support-secrets'))
      const { mode, last_success_at, last_error, last_error_at } = r.inbound
      const base = { secrets: r.secrets, minLength: r.min_length }
      if (mode !== 'pull') return base
      return {
        ...base,
        optional: ['AGNES_SUPPORT_PUSH_SECRET'],
        problem: last_error ?? undefined,
        facts: [
          { label: 'Tracker changes', value: 'Pulled by this instance' },
          { label: 'Last pulled', value: <Timestamp value={last_success_at} empty="Not yet" /> },
          ...(last_error
            ? [{ label: 'Last failed pull', value: <Timestamp value={last_error_at} /> }]
            : []),
        ],
      }
    },
    put: async (name, value) => {
      const r = await unwrap(
        api.PUT('/api/admin/support-secrets/{name}', {
          params: { path: { name } },
          body: { value },
        }),
      )
      return r.active
        ? SAVED
        : 'Stored, but the server environment sets this too and wins. The stored value is used once that setting is removed.'
    },
    remove: async (name) => {
      await unwrap(api.DELETE('/api/admin/support-secrets/{name}', { params: { path: { name } } }))
    },
  }
}

export const messagingModules: ConnectionModule[] = [
  {
    area: 'integrations',
    replaces: ['slack-secrets-section'],
    render: ({ api }) => <ServiceCards service={slackService(api)} />,
  },
  {
    area: 'integrations',
    replaces: [],
    render: ({ api }) => <ServiceCards service={teamsService(api)} />,
  },
  {
    area: 'integrations',
    replaces: [],
    render: ({ api, data }) =>
      valueOf(data, 'google_chat.enabled') === true ? <GoogleChatCard api={api} /> : null,
  },
  {
    area: 'integrations',
    replaces: ['jira-secrets-section'],
    render: ({ api }) => <ServiceCards service={jiraService(api)} />,
  },
  {
    area: 'integrations',
    replaces: ['support-secrets-section'],
    render: ({ api }) => <ServiceCards service={supportService(api)} />,
  },
]
