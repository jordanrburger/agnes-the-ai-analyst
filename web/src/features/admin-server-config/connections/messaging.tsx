// Slack, Jira and the support mirror: each service keeps its secrets in the server vault.
// None of the three has a live test on the server, so a saved secret reads "saved, not tested"
// and never "Working". A card holds one secret, so a service with several gets one card per
// secret; the first carries the service's own notes.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { AppLink, settingAnchor } from '../../../patterns/settingsParts'
import type { SettingsResponse } from '../api'
import { Loading, TrackedConnectionCard, type ConnectionModule } from './shared'

interface SecretRow {
  name: string
  source: string
  has_value: boolean
  usable?: boolean
}

interface ServiceState {
  secrets: SecretRow[]
  /** Support only: the shortest value the server accepts. */
  minLength?: number
  /** Jira only: where each plain setting comes from. */
  settings?: { name: string; source: string }[]
}

interface SecretSpec {
  name: string
  label: string
  /** Missing it leaves the service incomplete once another required secret is saved. */
  required: boolean
}

interface ServiceSpec {
  cardId: string
  title: string
  about: string
  /** Query key for the service's secrets. */
  queryKey: string
  what: string
  secrets: SecretSpec[]
  /** Whole-service guidance, shown in the first card. */
  intro: ReactNode
  /** The server setting a secret comes from, for the "ask whoever runs it" line. */
  envName: (name: string) => string
  /** True when a secret from the environment can't be replaced here. */
  envLocks: boolean
  load: () => Promise<ServiceState>
  put: (name: string, value: string) => Promise<string>
  remove: (name: string) => Promise<void>
}

const VAULT_MISSING =
  "This server has no vault key, so secrets can't be stored. Ask whoever runs it to set AGNES_VAULT_KEY."

/** Plain words for a failed save: no status codes, no "code: " prefixes. */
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

/** One status for the whole service, from every secret's state. */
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

function ServiceCards({ service, classicHref }: { service: ServiceSpec; classicHref?: string }) {
  const queryClient = useQueryClient()
  const queryKey = ['server-config', service.queryKey]
  const state = useQuery({ queryKey, queryFn: service.load })
  if (state.isError && needsPostgres(state.error))
    return (
      <p className="settings__hint">
        {service.what} are available on servers that use the Postgres database.
      </p>
    )
  if (!state.data) return <Loading failed={state.isError} what={service.what.toLowerCase()} />
  const { secrets, minLength, settings } = state.data
  const refresh = () => queryClient.invalidateQueries({ queryKey })
  const rowOf = (spec: SecretSpec): SecretRow =>
    secrets.find((r) => r.name === spec.name) ?? {
      name: spec.name,
      source: 'unset',
      has_value: false,
    }
  const notes: ReactNode[] = [service.intro]
  if (classicHref)
    notes.push(
      <a href={classicHref} target="_blank" rel="noopener">
        Slack app manifest: open classic settings ↗
      </a>,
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
      status={serviceStatus(secrets, service.secrets, minLength)}
      statusNote="can't be tested from here"
      note={notes.map((n, i) => (
        <p key={i}>{n}</p>
      ))}
      facts={
        settings?.length
          ? settings.map((s) => ({
              label: JIRA_FIELD[s.name] ?? `Jira ${s.name.replace(/_/g, ' ')}`,
              // Edited with the other Jira settings further down the page.
              value: (
                <>
                  {SOURCE_WORDS[s.source] ?? s.source} ·{' '}
                  <AppLink
                    href={`/admin/server-config-next/integrations#${settingAnchor(`jira.${s.name}`)}`}
                    aria-label={`Change ${JIRA_FIELD[s.name] ?? s.name.replace(/_/g, ' ')}`}
                  >
                    Change
                  </AppLink>
                </>
              ),
            }))
          : undefined
      }
      keyFields={service.secrets.map((spec) => {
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
          // Only a vault value can be removed here; the environment owns the rest.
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
    about: "Lets the Agnes bot post and read in your company's Slack.",
    queryKey: 'slack-secrets',
    what: 'Slack settings',
    envLocks: true,
    envName: (name) => name,
    intro:
      "Create the Slack app from the manifest on the classic settings page (it already has this server's address filled in), then paste its tokens here. The bot needs the bot token and the signing secret. The app token is only for Socket Mode, for servers without a public web address.",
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
    load: async () => ({ secrets: (await unwrap(api.GET('/api/admin/slack-secrets'))).secrets }),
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
    about: 'Lets Agnes read issues from your Jira and check its updates.',
    queryKey: 'jira-secrets',
    what: 'Jira settings',
    envLocks: false,
    envName: (name) => names[name] ?? name,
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
      return { secrets: r.secrets, minLength: r.min_length }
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

const classicHref = (data: SettingsResponse, id: string) =>
  data.cards.find((c) => c.card_id === id)?.href

/** Replaces classic cards: slack-secrets-section, jira-secrets-section, support-secrets-section. */
export const messagingModules: ConnectionModule[] = [
  {
    area: 'integrations',
    replaces: ['slack-secrets-section'],
    render: ({ data, api }) => (
      <ServiceCards
        service={slackService(api)}
        classicHref={classicHref(data, 'slack-secrets-section')}
      />
    ),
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
