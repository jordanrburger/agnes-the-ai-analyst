import {
  formatTimestamp,
  knownStepKind,
  STEP_KIND_LABEL,
  STEP_KINDS,
  StepKindIcon,
} from '../../patterns'
import type { ReactNode } from 'react'
import type { NoteItem } from '../../patterns/Note'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import type { AttentionItem, SetupStep } from '../../patterns/SettingsOverview'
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
import type {
  ApiSetting,
  HistoryResponse,
  OverviewResponse,
  SaveResponse,
  SettingsResponse,
} from './api'
import { currentBrand } from '../../brand'
import { isChatSetting, placeChatSetting } from './aiProviders/chatModels'
import {
  ALIAS_OPTIONS,
  cardCopy,
  DOMAIN,
  EMPTY_LABELS,
  EXAMPLES,
  GROUP_LISTS,
  OPTION_LABELS,
  ownWorkModel,
  SHOWS_IN,
  TOOL_GROUP_OTHER,
  TOOL_LISTS,
  TOOL_NAME,
  TOOL_NOT_SERVED,
  UPLOADS,
} from './copy'

export const BASE = '/admin/server-config'
export const HISTORY_HREF = `${BASE}/history`
const AUTO_AUDIENCE_HINTS = 'corporate_memory_v2.auto_audience_hints'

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

function optionLabel(value: string): string {
  if (OPTION_LABELS[value]) return OPTION_LABELS[value]
  const words = value.replace(/[_-]+/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : value
}

function kindOf(s: ApiSetting): SettingKind {
  if (s.kind === 'text' && s.option_labels && !s.control) return 'select'
  return (KINDS as readonly string[]).includes(s.kind) ? (s.kind as SettingKind) : 'text'
}

function controlOf(s: ApiSetting): SettingControl | undefined {
  const c = s.control ?? undefined
  return c && (CONTROLS as readonly string[]).includes(c) ? (c as SettingControl) : undefined
}

function savedAs(s: ApiSetting, known: readonly string[]): (value: string) => string {
  if (!GROUP_LISTS[s.key]?.anyCase) return (value) => value
  const byFolded = new Map(known.map((value) => [value.toLowerCase(), value]))
  return (value) => byFolded.get(value.toLowerCase()) ?? value
}

function unknownValues(s: ApiSetting, known: readonly string[]): string[] {
  if (typeof s.value === 'string') return s.value && !known.includes(s.value) ? [s.value] : []
  if ((!GROUP_LISTS[s.key] && !TOOL_LISTS.includes(s.key)) || !Array.isArray(s.value)) return []
  const same = savedAs(s, known)
  return s.value.filter(
    (value): value is string => typeof value === 'string' && !known.includes(same(value)),
  )
}

interface ToolOption {
  value: string
  label: string
  description?: string
  group?: string
  groupIcon?: ReactNode
  rank: number
}

function toolOption(
  value: string,
  label: string,
  description: string,
  origin: string,
  group: string,
) {
  if (origin === 'agnes') {
    const kind = knownStepKind(value)
    return {
      value,
      label,
      description,
      group: kind ? STEP_KIND_LABEL[kind] : TOOL_GROUP_OTHER,
      groupIcon: kind ? <StepKindIcon kind={kind} /> : undefined,
      rank: kind ? STEP_KINDS.indexOf(kind) : STEP_KINDS.length,
    }
  }
  if (origin === 'connection')
    return {
      value,
      label,
      description,
      group,
      groupIcon: <StepKindIcon kind="connection" />,
      rank: STEP_KINDS.length + 2,
    }
  return { value, label, description, group, rank: STEP_KINDS.length + 1 }
}

function toolOptions(options: ToolOption[]) {
  return options
    .sort((a, b) => a.rank - b.rank || (a.group ?? '').localeCompare(b.group ?? ''))
    .map(({ rank: _rank, ...option }) => option)
}

function optionsOf(s: ApiSetting) {
  const labels = s.option_labels ?? {}
  const hidden = ALIAS_OPTIONS[s.key] ?? []
  const values = (s.options ?? Object.keys(labels)).filter(
    (v) => !hidden.includes(v) || v === s.value,
  )
  if (!values.length) return undefined
  const unknown = unknownValues(s, values)
  values.push(...unknown)
  if (TOOL_LISTS.includes(s.key))
    return toolOptions(
      values.map((value) => {
        if (unknown.includes(value))
          return {
            value,
            label: `${value} (not recognised)`,
            group: TOOL_NOT_SERVED,
            rank: STEP_KINDS.length + 3,
          }
        const [label, description, group, origin] = labels[value] ?? []
        return toolOption(value, label || value, description ?? '', origin ?? '', group ?? '')
      }),
    )
  return values.map((value) => {
    if (unknown.includes(value))
      return { value, label: `${value} (not recognised)`, description: undefined }
    const [label, description] = labels[value] ?? []
    return {
      value,
      label: label || optionLabel(value),
      description: description || undefined,
      unavailable: s.unavailable_options?.[value],
    }
  })
}

const SHORT_LOCK = 120

function lockReason(s: ApiSetting): string | null {
  if (s.lock_reason && s.lock_reason.length <= SHORT_LOCK) return s.lock_reason
  if (s.env_var && (s.locked || s.lock_reason))
    return `Set by the server operator (${s.env_var}). Change it there, or ask your operator.`
  if (s.locked || s.lock_reason)
    return "Can't be changed on this page. It's set in the server configuration, so ask your operator."
  return null
}

function offerSearchProviders(data: SettingsResponse, byKey: Map<string, SettingItem>) {
  const saved = data.settings.find((s) => s.key === 'ai.providers')?.value
  const names = Object.entries((saved ?? {}) as Record<string, { provider?: unknown } | null>)
    .filter(
      ([, block]) =>
        String(block?.provider ?? '')
          .trim()
          .toLowerCase() === 'openai_compat',
    )
    .map(([name]) => name)
    .sort()
  for (const part of ['search.embeddings', 'search.reranker']) {
    const item = byKey.get(`${part}.provider`)
    if (!item) continue
    const picked = typeof item.value === 'string' ? item.value : ''
    item.kind = 'select'
    item.control = undefined
    item.options = [
      { value: '', label: 'None' },
      ...names.map((name) => ({ value: name, label: name })),
    ]
    if (picked && !names.includes(picked))
      item.options.push({ value: picked, label: `${picked} (not usable)` })
    if (item.options.length === 1)
      item.options.push({
        value: '_none',
        label: 'No provider yet',
        unavailable:
          'Turn on “Route AI calls by task”, then add an “Other compatible service” provider on the AI page.',
      })
    if (item.options.length > QUICK_FILTER_THRESHOLD) {
      item.control = 'model'
      item.pickOnly = true
    }
    if (picked && byKey.get(`${part}.url`)?.value)
      item.warning ??= 'The address below is set, so this provider is not used.'
  }
}

export function toItems(data: SettingsResponse): SettingItem[] {
  const listed = providerListOn(data)
  const invalidPaths = new Set(
    (data.stored_issues ?? [])
      .filter((issue) => issue.problem === 'invalid')
      .map((issue) => JSON.stringify(issue.path)),
  )
  const items = data.settings.map((s) => {
    const invalidOverride =
      invalidPaths.size > 0 && invalidPaths.has(JSON.stringify([s.section, ...s.path]))
    const repairLabel =
      invalidOverride && s.key === AUTO_AUDIENCE_HINTS ? 'Keep these audiences' : undefined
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
      secretSet: s.secret_set ?? null,
      note: SHOWS_IN[s.key],
      example: EXAMPLES[s.key],
      overridden: s.overridden,
      resetValue: (s.reset_value ?? null) as SettingValue,
      resetFrom: s.reset_source,
      technical: s.lock_reason && s.lock_reason.length > SHORT_LOCK ? s.lock_reason : undefined,
      emptyLabel: EMPTY_LABELS[s.key],
      repairLabel,
      warning: repairLabel
        ? 'The saved value is invalid. Only valid audiences are shown.'
        : invalidOverride
          ? 'The saved value is invalid. To remove it, review stored settings in Server & operations.'
          : undefined,
    }
    if (item.control === 'chips' && s.key === 'auth.allowed_domain') item.accepts = DOMAIN
    if (TOOL_LISTS.includes(s.key)) item.accepts = TOOL_NAME
    if (GROUP_LISTS[s.key]) {
      item.allowNone = true
      const same = savedAs(s, Object.keys(s.option_labels ?? {}))
      if (Array.isArray(item.value))
        item.value = item.value.map((value) => (typeof value === 'string' ? same(value) : value))
    }
    if (item.control === 'upload' && UPLOADS[s.key]) item.upload = UPLOADS[s.key]
    if (!listed) return item
    if (s.key === 'ai.model') return { ...item, ...ownWorkModel(currentBrand().full) }
    return placeChatSetting(item)
  })
  const byKey = new Map(items.map((i) => [i.key, i]))
  offerSearchProviders(data, byKey)
  const searchModel = byKey.get('search.embeddings.builtin_model')
  if (
    searchModel &&
    searchModel.value !== 'keboola-gpu' &&
    (byKey.get('search.embeddings.url')?.value || byKey.get('search.embeddings.provider')?.value)
  )
    searchModel.warning ??=
      'An embedding model address or provider is set below. It reads documents and artifacts instead of the model chosen here.'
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
      current: switchItem.value,
      text:
        values.length === 1 && values[0] === true
          ? `“${switchItem.label}” is on`
          : listed && PROVIDER_LIST_SETTINGS.includes(rule.key)
            ? `the main provider is ${named.join(' or ')}`
            : `${switchItem.label} is ${named.join(' or ')}`,
    }
  }
  return items
}

function storedIssueKey(path: string[]): string {
  const bytes = new TextEncoder().encode(JSON.stringify(path))
  return `stored-issue-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`
}

export function storedIssueItems(data: SettingsResponse): SettingItem[] {
  return (data.stored_issues ?? []).map(({ path, problem }) => {
    const identity = JSON.stringify(path)
    const setting =
      problem === 'invalid'
        ? data.settings.find((s) => JSON.stringify([s.section, ...s.path]) === identity)
        : undefined
    return {
      key: storedIssueKey(path),
      label: path.map((part) => (/^[\w-]+$/.test(part) ? part : JSON.stringify(part))).join('.'),
      area: 'server',
      group: 'Stored settings to remove',
      tier: 'advanced',
      kind: 'readonly',
      value: problem === 'unknown' ? 'Unknown setting' : 'Invalid saved value',
      help:
        problem === 'unknown'
          ? 'Remove this key to clear it from saved settings.'
          : `Removing this value${setting ? ` for “${setting.label}”` : ''} restores the server's value or the default.`,
      defaultValue: null,
      source: 'changed',
      effect: setting?.effect ?? 'live',
      needsConfirmation: setting?.needs_confirmation || path[0] === 'auth' || path[0] === 'server',
      removeOnly: true,
    }
  })
}

export function locator(data: SettingsResponse) {
  const at = new Map(data.settings.map((s) => [s.key, { section: s.section, path: s.path }]))
  for (const { path } of data.stored_issues ?? []) {
    const [section, ...parts] = path
    if (section && parts.length) at.set(storedIssueKey(path), { section, path: parts })
  }
  return (key: string) => at.get(key)
}

export const AI_SETTINGS_REDESIGN = 'features.ai_settings_redesign'

export const PROVIDER_LIST_SETTINGS: readonly string[] = [
  'ai.provider',
  'ai.base_url',
  'ai.vertex.project_id',
  'ai.vertex.region',
  'ai.providers',
]

export function providerListOn(data: SettingsResponse): boolean {
  return data.settings.some((s) => s.key === AI_SETTINGS_REDESIGN && s.value === true)
}

export const CARD_SETTINGS: Record<string, string> = {
  'data_source.keboola.stack_url': 'card:source-keboola',
  'data_source.bigquery.project': 'card:source-bigquery',
  'artifacts.code_review.model': 'card:cfg-s-artifacts',
}

export function areaHref(area: string, target?: string): string {
  if (!target) return `${BASE}/${area}`
  const to = CARD_SETTINGS[target] ?? target
  const anchor = to.startsWith('card:') ? `card-${to.slice(5)}` : settingAnchor(to)
  return `${BASE}/${area}#${anchor}`
}

export function legacyTarget(data: SettingsResponse, hash: string): string | undefined {
  const anchor = hash.replace(/^#/, '')
  if (!anchor) return undefined
  const card = data.cards.find((c) => c.card_id === anchor)
  if (card) return card.href.startsWith(BASE) ? areaHref(card.area, `card:${anchor}`) : card.href
  const section = anchor.replace(/^cfg-s-/, '')
  const setting = data.settings.find((s) => s.section === section)
  return setting ? areaHref(setting.area) : undefined
}

function homeOf(data: SettingsResponse, area: string, key: string): string {
  return providerListOn(data) && isChatSetting(key) ? 'ai' : area
}

function areaName(data: SettingsResponse, id: string | null | undefined): string | undefined {
  return id ? data.areas.find((a) => a.id === id)?.name : undefined
}

export function navFor(
  data: SettingsResponse,
  overview: OverviewResponse | undefined,
  current: string,
): AreaNavProps {
  const storedIssueCount = data.stored_issues?.length ? 1 : 0
  return {
    overviewHref: BASE,
    historyHref: HISTORY_HREF,
    attentionCount: (overview?.attention.length ?? 0) + storedIssueCount,
    current,
    areas: data.areas.map((a) => ({
      id: a.id,
      name: a.name,
      href: areaHref(a.id),
      issues:
        (overview?.attention.filter((i) => i.area === a.id).length ?? 0) +
        (a.id === 'server' ? storedIssueCount : 0),
      operator: a.operator,
    })),
  }
}

export function storedIssueAttention(data: SettingsResponse): AttentionItem | undefined {
  const issues = data.stored_issues ?? []
  const first = issues[0]
  if (!first) return undefined
  return {
    id: 'stored-settings-to-remove',
    tone: 'warn',
    text: `${pluralize(issues.length, 'stored setting')} ${pluralWord(issues.length, 'needs', 'need')} review.`,
    action: 'Review stored settings',
    href: areaHref('server', storedIssueKey(first.path)),
  }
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

export function areaNotices(
  data: SettingsResponse,
  overview: OverviewResponse | undefined,
  area: string,
  revealSetting: (key: string) => void,
) {
  const notes: NoteItem[] = attentionItems(overview)
    .filter((a) => a.tone === 'warn' && a.href.startsWith(`${BASE}/${area}#card-`))
    .map(({ id, text }) => ({ id, tone: 'warn', title: text }))
  const stored = storedIssueAttention(data)
  const invalid = (data.stored_issues ?? []).find(
    (issue) =>
      issue.problem === 'invalid' &&
      data.settings.some(
        (s) =>
          s.area === area && JSON.stringify([s.section, ...s.path]) === JSON.stringify(issue.path),
      ),
  )
  const invalidSetting =
    invalid &&
    data.settings.find(
      (s) =>
        s.area === area && JSON.stringify([s.section, ...s.path]) === JSON.stringify(invalid.path),
    )
  const first = data.stored_issues?.[0]
  if (stored && first && (area === 'server' || invalid)) {
    notes.push({
      id: stored.id,
      tone: 'warn',
      title:
        area === 'server'
          ? stored.text
          : invalidSetting
            ? `The saved value of “${invalidSetting.label}” is invalid.`
            : 'This area has an invalid saved setting.',
      action:
        area === 'server'
          ? { label: stored.action, onClick: () => revealSetting(storedIssueKey(first.path)) }
          : invalidSetting?.key === AUTO_AUDIENCE_HINTS
            ? {
                label: 'Review audience settings',
                onClick: () => revealSetting(AUTO_AUDIENCE_HINTS),
              }
            : {
                label: stored.action,
                href: invalid ? areaHref('server', storedIssueKey(invalid.path)) : stored.href,
              },
    })
  }
  const chat = overview?.areas.chat?.summary ?? ''
  if (area === 'chat' && chat.includes('its own AI key'))
    notes.push({
      id: 'chat-needs-key',
      tone: 'warn',
      title:
        "Chat can't answer yet: it needs its own AI key, separate from the main one. Add it under Connections → Chat key, then turn Web chat on.",
    })
  return notes
}

export function warningFor(
  overview: OverviewResponse | undefined,
  key: string,
): string | undefined {
  const texts = (overview?.attention ?? []).filter((a) => a.target === key).map((a) => a.text)
  return texts.length ? texts.join(' ') : undefined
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
  const shown = new Set(data.settings.map((s) => s.key))
  return (overview?.restart.pending ?? []).map((p) => ({
    key: p.key,
    label: p.label,
    areaName: areaName(data, p.area) ?? p.area,
    savedAt: formatTimestamp(p.saved_at),
    savedBy: p.saved_by,
    href: shown.has(p.key) ? areaHref(homeOf(data, p.area, p.key), p.key) : undefined,
  }))
}

export function historyEntries(
  data: SettingsResponse,
  history: HistoryResponse | undefined,
): HistoryEntry[] | undefined {
  return history?.entries.map((h) => ({
    id: h.id,
    at: formatTimestamp(h.at),
    when: h.at,
    who: h.who,
    areaName: areaName(data, h.area),
    areas: [...new Set((h.changes ?? []).map((c) => c.area).filter((a): a is string => !!a))],
    items: h.items,
    lines: h.changes?.length
      ? h.changes.map((c) => ({
          text: c.text,
          href: c.key && c.area ? areaHref(homeOf(data, c.area, c.key), c.key) : undefined,
        }))
      : undefined,
  }))
}

export function searchIndex(data: SettingsResponse, overview?: OverviewResponse): SearchEntry[] {
  const listed = providerListOn(data)
  const chatModels = !!overview?.ai_chat?.sets_models
  const items = [...toItems(data), ...storedIssueItems(data)].filter(
    (i) => !listed || chatModels || !isChatSetting(i.key),
  )
  const cards = cardCopy(currentBrand().full)
  return [
    ...items.map((i) => ({
      id: i.key,
      title: i.label,
      where:
        i.essential !== null && i.essential !== undefined
          ? (areaName(data, i.area) ?? i.area)
          : [areaName(data, i.area), 'Advanced', i.group].filter(Boolean).join(' › '),
      help: [i.help, ...(i.options ?? []).map((o) => o.label)].filter(Boolean).join(' '),
      value: i.kind === 'secret' ? undefined : shownValue(i, i.value) || undefined,
      href:
        listed && PROVIDER_LIST_SETTINGS.includes(i.key)
          ? areaHref('ai', 'ai.api_key')
          : areaHref(i.area, i.key),
      kind: 'setting' as const,
      essential: i.essential !== null && i.essential !== undefined,
    })),
    ...data.cards
      .filter((c) => c.group !== 'Not active')
      .map((c) => {
        const copy = cards[`${c.card_id}:${c.group}`] ?? cards[c.card_id]
        return {
          id: `card:${c.card_id}`,
          title: copy?.title ?? c.title,
          where: `${areaName(data, c.area) ?? c.area} › Connections`,
          help: [copy?.about, ...c.items].filter(Boolean).join(' '),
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
      where: 'Instance settings',
      help: 'Who changed which setting and when',
      href: HISTORY_HREF,
      kind: 'connection' as const,
    },
  ]
}

export function savedMessage(
  count: number,
  result: Pick<SaveResponse, 'sections_effect' | 'restart_targets'>,
): string {
  const saved = `Saved ${pluralize(count, 'change')}.`
  const restart = Object.values(result.sections_effect ?? {}).some((e) => e !== 'live')
  if (!restart) return saved
  const applies = pluralWord(count, 'It applies', 'Some apply')
  return result.restart_targets.length
    ? `${saved} ${applies} after ${currentBrand().full} restarts.`
    : `${saved} ${applies} only after whoever runs the server restarts it.`
}
