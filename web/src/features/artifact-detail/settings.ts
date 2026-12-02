import type { FormValue, FormValues } from '../../patterns/FormPage'
import type { ArtifactDetail, ReaderMenuItem, SettingsUpdate } from './api'
import { pluralize } from '../../patterns/pluralize'

const text = (value: FormValue | undefined) =>
  typeof value === 'string' ? value : value == null ? '' : String(value)
const flag = (value: FormValue | undefined) => value === true || value === 'true'

export const MENU_FIELD = 'menu:'

export const artifactStatusOn = (
  settings: { status_enabled?: boolean | null } | null | undefined,
): boolean => settings?.status_enabled !== false

export const STATUS_EVENTS: ReadonlySet<string> = new Set(['expiry', 'final'])

export const artifactStatusWord = (status: string | null | undefined): 'Final' | 'Draft' | null =>
  status === 'final' ? 'Final' : status === 'draft' ? 'Draft' : null

export const artifactStatusFact = (
  status: string | null | undefined,
  expiresAt: string | null | undefined,
  statusOn: boolean,
  now: number = Date.now(),
): string | null => {
  if (status === 'trashed') return 'In trash'
  const word = statusOn ? artifactStatusWord(status) : null
  if (word !== 'Final') return word
  return expiresAt && Date.parse(expiresAt) <= now
    ? 'Final · Check validity'
    : 'Final · Ready for use'
}

export const settingsSectionForHash = (hash: string, chatEnabled: boolean): string | null =>
  hash === '#lifecycle' || hash === '#pd-readers' || (chatEnabled && hash === '#pd-chat')
    ? hash.slice(1)
    : null

export const validUntilDate = (value: ArtifactDetail['expires_at']): string => {
  if (!value) return ''
  if (/^\d{4}-\d{2}-\d{2}$/.test(String(value))) return String(value)
  const instant = Date.parse(String(value))
  if (!Number.isFinite(instant)) return ''
  return new Date(instant - 1).toISOString().slice(0, 10)
}

export const lifecycleValues = (
  artifact: ArtifactDetail,
  agentRef: string,
  redesigned = false,
): FormValues => ({
  status: artifact.status === 'final' ? 'final' : 'draft',
  expires_at: redesigned
    ? validUntilDate(artifact.expires_at)
    : artifact.expires_at
      ? String(artifact.expires_at).slice(0, 10)
      : '',
  expiry_reminder_days: artifact.expiry_reminder_days ?? null,
  expiry_reminder_agent_id: agentRef,
  expiry_remind_editors: Boolean(artifact.expiry_remind_editors),
})

export const REMIND_DAYS_PROBLEM =
  'Remind before expiry (days) must be a whole number between 0 and 365.'

export const lifecycleBody = (
  values: FormValues,
  initial: FormValues,
  enforced: boolean,
  owner: boolean,
  changedStatusOnly = false,
): SettingsUpdate => {
  const status = text(values.status ?? initial.status) === 'final' ? 'final' : 'draft'
  const days = values.expiry_reminder_days
  const parsed = days === null || days === '' ? null : Number(days)
  if (!enforced && parsed !== null && !(Number.isInteger(parsed) && parsed >= 0 && parsed <= 365))
    throw new Error(REMIND_DAYS_PROBLEM)
  const expires = text(values.expires_at)
  const agent = text(values.expiry_reminder_agent_id).trim()
  return {
    ...(!changedStatusOnly || status !== text(initial.status) ? { status } : {}),
    ...(status === 'final' && expires !== text(initial.expires_at)
      ? { expires_at: expires || null }
      : {}),
    ...(enforced ? {} : { expiry_reminder_days: parsed }),
    expiry_remind_editors: flag(values.expiry_remind_editors),
    ...(owner && agent !== text(initial.expiry_reminder_agent_id)
      ? { expiry_reminder_agent_id: agent || null }
      : {}),
  }
}

export const PRESENTATION_OPTIONS = [
  { value: 'off', label: 'Off' },
  { value: 'available', label: 'Available from the menu' },
  { value: 'start', label: 'Open as a presentation' },
]

export const readersValues = (artifact: ArtifactDetail, items: ReaderMenuItem[]): FormValues => ({
  presentation: artifact.presentation ?? 'available',
  reader_menu: artifact.reader_menu !== false,
  ...Object.fromEntries(items.map((item) => [`${MENU_FIELD}${item.key}`, item.checked])),
})

export const readersBody = (
  values: FormValues,
  items: ReaderMenuItem[],
  storedHidden: readonly string[] | null | undefined = [],
): SettingsUpdate => ({
  presentation: text(values.presentation),
  reader_menu: flag(values.reader_menu),
  ...(flag(values.reader_menu)
    ? {
        reader_menu_hidden: [
          ...(storedHidden ?? []).filter((key) => !items.some((item) => item.key === key)),
          ...items
            .filter((item) => !flag(values[`${MENU_FIELD}${item.key}`]))
            .map((item) => item.key),
        ],
      }
    : {}),
})

export const readersStatus = (
  artifact: ArtifactDetail,
  slides: number | null | undefined,
  hidden: number,
) =>
  [
    artifact.presentation === 'off'
      ? 'Presentation off'
      : artifact.presentation === 'start'
        ? 'Opens as a presentation'
        : 'Present from the menu',
    ...(slides ? ["author's slides"] : []),
    ...(artifact.reader_menu === false
      ? ['menu off']
      : hidden
        ? [`${pluralize(hidden, 'shortcut')} hidden`]
        : []),
  ].join(' · ')

export const chatValues = (artifact: ArtifactDetail): FormValues => ({
  chat_enabled: Boolean(artifact.chat_enabled),
  chat_agent_id: artifact.chat_agent_id ?? '',
  chat_suggested_questions: (artifact.chat_suggested_questions ?? []).join('\n'),
})

export const chatBody = (values: FormValues, initial: FormValues): SettingsUpdate => {
  const questions = text(values.chat_suggested_questions)
    .split('\n')
    .map((q) => q.trim())
    .filter(Boolean)
  return {
    ...(flag(values.chat_enabled) !== flag(initial.chat_enabled)
      ? { chat_enabled: flag(values.chat_enabled) }
      : {}),
    ...(text(values.chat_agent_id) !== text(initial.chat_agent_id)
      ? { chat_agent_id: text(values.chat_agent_id) || null }
      : {}),
    ...(text(values.chat_suggested_questions) !== text(initial.chat_suggested_questions)
      ? { chat_suggested_questions: questions }
      : {}),
  }
}
