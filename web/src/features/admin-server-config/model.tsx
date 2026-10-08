import { Button } from '@keboola/design'
import type { AreaCard, AttentionItem, SetupStep } from '../../patterns/SettingsOverview'
import {
  settingAnchor,
  shownValue,
  type AreaNavProps,
  type HistoryEntry,
  type PendingChange,
  type SearchEntry,
  type SettingControl,
  type SettingItem,
  type SettingKind,
  type SettingValue,
} from '../../patterns/settingsParts'
import type { ApiSetting, HistoryResponse, OverviewResponse, SettingsResponse } from './api'
import { ALIAS_OPTIONS, CARD_COPY, DOMAIN, EXAMPLES, OPTION_LABELS, SHOWS_IN } from './copy'

export const BASE = '/admin/server-config-next'
export const HISTORY_HREF = `${BASE}/history`

const KINDS: readonly SettingKind[] = [
  'text',
  'integer',
  'number',
  'toggle',
  'select',
  'list',
  'map',
  'json',
  'secret',
  'readonly',
]

const CONTROLS: readonly SettingControl[] = [
  'chips',
  'checks',
  'radio',
  'seg',
  'swatches',
  'money',
  'duration',
  'model',
  'upload',
  'secret',
  'toggle',
  'number',
  'text',
]

/** "paper" → "Paper", "any_evidence" → "Any evidence"; known values get their own wording. */
function optionLabel(value: string): string {
  if (OPTION_LABELS[value]) return OPTION_LABELS[value]
  const words = value.replace(/[_-]+/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : value
}

function kindOf(s: ApiSetting): SettingKind {
  // A text setting with a fixed set of values is picked from a list, not typed.
  if (s.kind === 'text' && s.option_labels && !s.control) return 'select'
  return (KINDS as readonly string[]).includes(s.kind) ? (s.kind as SettingKind) : 'text'
}

function controlOf(s: ApiSetting): SettingControl | undefined {
  const c = s.control ?? undefined
  return c && (CONTROLS as readonly string[]).includes(c) ? (c as SettingControl) : undefined
}

function optionsOf(s: ApiSetting) {
  const labels = s.option_labels ?? {}
  const hidden = ALIAS_OPTIONS[s.key] ?? []
  const values = (s.options ?? Object.keys(labels)).filter(
    (v) => !hidden.includes(v) || v === s.value,
  )
  if (!values.length) return undefined
  // A stored value the list doesn't know (a typo, an old spelling) stays visible and named.
  const unknown =
    typeof s.value === 'string' && s.value && !values.includes(s.value) ? s.value : null
  if (unknown) values.push(unknown)
  return values.map((value) => {
    if (value === unknown)
      return { value, label: `${value} (not recognised)`, description: undefined }
    const [label, description] = labels[value] ?? []
    return { value, label: label || optionLabel(value), description: description || undefined }
  })
}

const SHORT_LOCK = 120

/** A short, plain reason a setting can't be changed here; long engineering detail moves to Details. */
function lockReason(s: ApiSetting): string | null {
  if (s.lock_reason && s.lock_reason.length <= SHORT_LOCK) return s.lock_reason
  if (s.env_var && (s.locked || s.lock_reason))
    return `Set by the server operator (${s.env_var}). Change it there, or ask your operator.`
  if (s.locked || s.lock_reason)
    return "Can't be changed on this page. It's set in the server configuration, so ask your operator."
  return null
}

export function toItems(data: SettingsResponse): SettingItem[] {
  const items = data.settings.map((s) => {
    const item: SettingItem = {
      key: s.key,
      area: s.area,
      group: s.group,
      essential: s.essential ?? null,
      label: s.label,
      help: s.help ?? undefined,
      tier: s.tier === 'advanced' ? 'advanced' : 'basic',
      kind: kindOf(s),
      control: controlOf(s),
      options: optionsOf(s),
      unit: s.unit ?? null,
      displayScale: s.display_scale ?? null,
      value: (s.value ?? null) as SettingValue,
      defaultValue: (s.default ?? null) as SettingValue,
      source: s.source,
      lockedReason: lockReason(s),
      effect: s.effect,
      needsConfirmation: s.needs_confirmation,
      inactive: s.inactive,
      secretSet: s.secret_set ?? null,
      note: SHOWS_IN[s.key],
      example: EXAMPLES[s.key],
      overridden: s.overridden,
      resetValue: (s.reset_value ?? null) as SettingValue,
      resetFrom: s.reset_source,
      technical: s.lock_reason && s.lock_reason.length > SHORT_LOCK ? s.lock_reason : undefined,
    }
    if (item.control === 'chips' && s.key === 'auth.allowed_domain') item.accepts = DOMAIN
    return item
  })
  const byKey = new Map(items.map((i) => [i.key, i]))
  for (const s of data.settings) {
    const rule = s.only_when
    const switchItem = rule ? byKey.get(rule.key) : undefined
    const item = byKey.get(s.key)
    if (!rule || !switchItem || !item) continue
    const values = rule.values as SettingValue[]
    const named = values.map(
      (v) => switchItem.options?.find((o) => o.value === v)?.label ?? String(v),
    )
    item.onlyWhen = {
      key: rule.key,
      values,
      text:
        values.length === 1 && values[0] === true
          ? `“${switchItem.label}” is on`
          : `${switchItem.label} is ${named.join(' or ')}`,
    }
  }
  return items
}

/** Where each setting goes in the save request. */
export function locator(data: SettingsResponse) {
  const at = new Map(data.settings.map((s) => [s.key, { section: s.section, path: s.path }]))
  return (key: string) => at.get(key)
}

/** Settings edited inside a connection card: the card is their only place on the page, and
    links to them land on the card. */
export const CARD_SETTINGS: Record<string, string> = {
  'data_source.keboola.stack_url': 'card:source-keboola',
  'data_source.bigquery.project': 'card:source-bigquery',
  'artifacts.code_review.model': 'card:cfg-s-artifacts',
}

export function areaHref(area: string, target?: string): string {
  if (!target) return `${BASE}/${area}`
  // History lines, restart notes and search all link a setting the same way.
  const to = CARD_SETTINGS[target] ?? target
  const anchor = to.startsWith('card:') ? `card-${to.slice(5)}` : settingAnchor(to)
  return `${BASE}/${area}#${anchor}`
}

const TIME = new Intl.DateTimeFormat(undefined, {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
})

export function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : TIME.format(d)
}

function areaName(data: SettingsResponse, id: string | null | undefined): string | undefined {
  return id ? data.areas.find((a) => a.id === id)?.name : undefined
}

export function navFor(
  data: SettingsResponse,
  overview: OverviewResponse | undefined,
  current: string,
): AreaNavProps {
  return {
    overviewHref: BASE,
    historyHref: HISTORY_HREF,
    attentionCount: overview?.attention.length,
    current,
    areas: data.areas.map((a) => ({
      id: a.id,
      name: a.name,
      href: areaHref(a.id),
      issues: overview?.attention.filter((i) => i.area === a.id).length,
      operator: a.operator,
    })),
  }
}

export function areaCards(
  data: SettingsResponse,
  overview: OverviewResponse | undefined,
): AreaCard[] {
  return data.areas.map((a) => {
    const rows = data.settings.filter((s) => s.area === a.id)
    const essentials = rows.filter((s) => s.essential !== null && s.essential !== undefined).length
    const cards = data.cards.filter((c) => c.area === a.id && c.group !== 'Not active').length
    return {
      id: a.id,
      name: a.name,
      about: a.about,
      tone: overview?.areas[a.id]?.status ?? 'off',
      summary: overview?.areas[a.id]?.summary ?? '',
      href: areaHref(a.id),
      essentials,
      more: rows.length - essentials,
      connections: cards,
      operator: a.operator,
    }
  })
}

export function attentionItems(overview: OverviewResponse | undefined): AttentionItem[] {
  return (overview?.attention ?? []).map((a) => ({
    id: a.id,
    tone: a.severity === 'bad' ? 'bad' : 'warn',
    text: a.text,
    action: a.action,
    href: areaHref(a.area, a.target),
  }))
}

const SIGNIN: Record<string, string> = {
  google: 'Google',
  email: 'Email link',
  password: 'Password',
  keboola: 'Keboola',
  microsoft: 'Microsoft',
}

export function signinNames(methods: string[]): string {
  return methods.map((m) => SIGNIN[m] ?? m).join(', ')
}

/** Notes at the top of an area page: server problems tied to a connection rather than to one
    setting, plus why chat can't work yet. */
export function areaNotices(overview: OverviewResponse | undefined, area: string) {
  const notes: { id: string; tone: 'bad' | 'warn'; text: string }[] = attentionItems(overview)
    .filter((a) => a.href.startsWith(`${BASE}/${area}#card-`))
    .map(({ id, tone, text }) => ({ id, tone, text }))
  const chat = overview?.areas.chat?.summary ?? ''
  if (area === 'chat' && chat.includes('its own AI key'))
    notes.push({
      id: 'chat-needs-key',
      tone: 'warn',
      text: "Chat can't answer yet: it needs its own AI key, separate from the main one. Add it under Connections → Chat key, then turn Web chat on.",
    })
  return notes
}

/** A failing server check that points at this setting, shown under it. */
export function warningFor(
  overview: OverviewResponse | undefined,
  key: string,
): string | undefined {
  return overview?.attention.find((a) => a.target === key)?.text
}

export function setupSteps(overview: OverviewResponse | undefined): SetupStep[] {
  return (overview?.setup ?? []).map((s) => ({
    id: s.id,
    label: s.label,
    done: s.done,
    href: areaHref(s.area, s.target),
  }))
}

export function pendingChanges(
  data: SettingsResponse,
  overview: OverviewResponse | undefined,
): PendingChange[] {
  return (overview?.restart.pending ?? []).map((p) => ({
    key: p.key,
    label: p.label,
    areaName: areaName(data, p.area) ?? p.area,
    savedAt: when(p.saved_at),
    savedBy: p.saved_by,
    href: areaHref(p.area, p.key),
  }))
}

export function historyEntries(
  data: SettingsResponse,
  history: HistoryResponse | undefined,
): HistoryEntry[] | undefined {
  return history?.entries.map((h) => ({
    id: h.id,
    at: when(h.at),
    when: h.at,
    who: h.who,
    areaName: areaName(data, h.area),
    areas: [...new Set((h.changes ?? []).map((c) => c.area).filter((a): a is string => !!a))],
    items: h.items,
    lines: h.changes?.length
      ? h.changes.map((c) => ({
          text: c.text,
          href: c.key && c.area ? areaHref(c.area, c.key) : undefined,
        }))
      : undefined,
  }))
}

export function searchIndex(data: SettingsResponse): SearchEntry[] {
  const items = toItems(data)
  return [
    ...items
      .filter((i) => !i.inactive)
      .map((i) => ({
        id: i.key,
        title: i.label,
        where:
          i.essential !== null && i.essential !== undefined
            ? (areaName(data, i.area) ?? i.area)
            : [areaName(data, i.area), 'Advanced', i.group].filter(Boolean).join(' › '),
        // Option names count too, so "password" finds the sign-in methods.
        help: [i.help, ...(i.options ?? []).map((o) => o.label)].filter(Boolean).join(' '),
        value: i.kind === 'secret' ? undefined : shownValue(i, i.value) || undefined,
        href: areaHref(i.area, i.key),
        kind: 'setting' as const,
        essential: i.essential !== null && i.essential !== undefined,
      })),
    ...data.cards
      .filter((c) => c.group !== 'Not active')
      .map((c) => {
        const copy = CARD_COPY[`${c.card_id}:${c.group}`] ?? CARD_COPY[c.card_id]
        return {
          id: `card:${c.card_id}`,
          title: copy?.title ?? c.title,
          where: `${areaName(data, c.area) ?? c.area} › Connections`,
          help: [copy?.about, ...c.items].filter(Boolean).join(' '),
          // Each data source has its own card; the rest land on the card for their id.
          href:
            c.card_id === 'cfg-s-data_source' && ['Keboola', 'BigQuery'].includes(c.group)
              ? `${BASE}/${c.area}#card-source-${c.group.toLowerCase()}`
              : areaHref(c.area, `card:${c.card_id}`),
          kind: 'connection' as const,
        }
      }),
    {
      id: 'transfer',
      title: 'Export or import settings',
      where: 'Server & operations',
      help: 'Backup copy restore move settings to another instance',
      href: areaHref('server'),
      kind: 'connection' as const,
    },
    {
      id: 'history',
      title: 'Change history',
      where: 'Server config',
      help: 'Who changed which setting and when',
      href: HISTORY_HREF,
      kind: 'connection' as const,
    },
  ]
}

/** Stage 1: connection cards still live on the classic page; each opens it in a new tab. */
export function ClassicConnections({
  data,
  area,
  skip = [],
}: {
  data: SettingsResponse
  area: string
  skip?: string[]
}) {
  const cards = data.cards.filter(
    (c) => c.area === area && c.group !== 'Not active' && !skip.includes(c.card_id),
  )
  if (!cards.length) return null
  return (
    <div className="connection">
      <p className="settings__hint">Still on the classic settings page for now</p>
      <ul className="tw:m-0 tw:p-0 tw:list-none">
        {cards.map((c) => {
          const copy = CARD_COPY[`${c.card_id}:${c.group}`] ?? CARD_COPY[c.card_id]
          return (
            <li
              key={c.card_id + c.group}
              id={`card-${c.card_id}`}
              className="tw:flex tw:items-center tw:justify-between tw:gap-4 tw:py-2"
            >
              <span className="tw:flex tw:flex-col">
                <strong className="tw:text-sm">{copy?.title ?? c.title}</strong>
                <span className="tw:text-xs tw:text-muted-foreground">
                  {copy?.about ?? c.items.slice(0, 3).join(', ')}
                </span>
              </span>
              <Button variant="outline" size="small" asChild>
                <a href={c.href} target="_blank" rel="noopener">
                  Open classic settings ↗
                </a>
              </Button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
