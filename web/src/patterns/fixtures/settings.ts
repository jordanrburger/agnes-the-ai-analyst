import type { AttentionItem, SetupStep } from '../SettingsOverview'
import type { AreaNavProps, HistoryEntry, SearchEntry, SettingItem } from '../settingsParts'

export interface WorkspaceSettings {
  items: SettingItem[]
}

const base = {
  source: 'default',
  effect: 'live',
  tier: 'basic',
} as const

export const WORKSPACE_ITEMS: SettingItem[] = [
  {
    ...base,
    key: 'access.domains',
    area: 'access',
    group: 'Sign-in',
    essential: 1,
    control: 'chips',
    label: 'Who can sign in',
    help: 'People with an email at these domains can sign in.',
    kind: 'list',
    value: [],
    defaultValue: [],
    needsConfirmation: true,
    effect: 'restart',
    accepts: { test: (v) => /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(v), example: 'acme.com' },
    warning: 'Anyone with a Google account can sign in.',
  },
  {
    ...base,
    key: 'access.methods',
    area: 'access',
    group: 'Sign-in',
    essential: 2,
    control: 'checks',
    label: 'Ways to sign in',
    kind: 'list',
    options: [
      { value: 'google', label: 'Google' },
      { value: 'email', label: 'Email link' },
    ],
    value: ['google'],
    defaultValue: ['google'],
  },
  {
    ...base,
    key: 'access.api_key',
    area: 'access',
    group: 'Keys',
    label: 'Storage API key',
    kind: 'secret',
    value: null,
    defaultValue: null,
    secretSet: true,
    source: 'changed',
  },
  {
    ...base,
    key: 'access.legacy_mode',
    area: 'access',
    group: 'Keys',
    label: 'Legacy mode',
    kind: 'toggle',
    value: false,
    defaultValue: false,
  },
  {
    ...base,
    key: 'look.name',
    area: 'look',
    group: 'Branding',
    essential: 1,
    control: 'text',
    label: 'Instance name',
    help: 'Shown in the browser tab and on the sign-in page.',
    kind: 'text',
    value: 'Acme Analytics',
    defaultValue: null,
    source: 'changed',
    overridden: true,
    resetValue: 'Acme',
    resetFrom: 'config_file',
  },
  {
    ...base,
    key: 'look.nav',
    area: 'look',
    group: 'Branding',
    essential: 2,
    control: 'seg',
    label: 'Menu style',
    kind: 'select',
    options: [
      { value: 'sidebar', label: 'Sidebar' },
      { value: 'top', label: 'Top bar' },
    ],
    value: 'sidebar',
    defaultValue: 'sidebar',
  },
  {
    ...base,
    key: 'look.spend',
    area: 'look',
    group: 'Limits',
    essential: 3,
    control: 'money',
    label: 'Daily spend per person',
    kind: 'number',
    unit: 'a day',
    value: 20,
    defaultValue: 20,
  },
  {
    ...base,
    key: 'look.retention',
    area: 'look',
    group: 'Pages',
    label: 'Keep activity for',
    kind: 'integer',
    control: 'duration',
    unit: 'days',
    value: 0,
    defaultValue: 0,
    effect: 'restart',
  },
  {
    ...base,
    key: 'look.scan_cap',
    area: 'look',
    group: 'Limits',
    label: 'Query scan cap',
    kind: 'number',
    unit: 'GiB',
    displayScale: 1073741824,
    value: 5368709120,
    defaultValue: 5368709120,
    source: 'env',
    lockedReason: 'Set by the server operator (SCAN_CAP). Change it there.',
  },
]

const SQUARE_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#0073D1"/></svg>'

export const UPLOAD_ITEMS: SettingItem[] = [
  {
    ...base,
    key: 'look.logo',
    area: 'look',
    group: 'Branding',
    essential: 4,
    control: 'upload',
    label: 'Logo',
    help: 'Replaces the logo in the menu and on the sign-in page.',
    kind: 'text',
    value: SQUARE_SVG,
    defaultValue: null,
    source: 'changed',
  },
  {
    ...base,
    key: 'look.tab_icon',
    area: 'look',
    group: 'Branding',
    essential: 5,
    control: 'upload',
    label: 'Browser tab icon',
    help: 'The small icon in the browser tab. Upload a PNG, ICO or SVG file, or type a web address or a path.',
    kind: 'text',
    value: null,
    defaultValue: null,
    upload: {
      accept: { 'image/png': ['.png'], 'image/x-icon': ['.ico'], 'image/svg+xml': ['.svg'] },
      types: 'PNG, ICO or SVG',
      maxBytes: 50 * 1024,
      store: 'href',
      link: true,
    },
  },
]

export const WORKSPACE_AREAS: {
  id: string
  name: string
  about: string
  tone: 'ok' | 'warn' | 'bad' | 'off'
  summary: string
  href: string
  essentials: number
  more: number
  connections?: number
  operator?: boolean
}[] = [
  {
    id: 'access',
    name: 'Sign-in & access',
    about: 'Who can sign in and how.',
    tone: 'bad',
    summary: 'Open to any Google account',
    href: '/settings/access',
    essentials: 2,
    more: 2,
  },
  {
    id: 'look',
    name: 'Look & feel',
    about: 'Name, menu and limits.',
    tone: 'ok',
    summary: 'Acme Analytics',
    href: '/settings/look',
    essentials: 3,
    more: 2,
  },
  {
    id: 'server',
    name: 'Server',
    about: 'Addresses, logs and restarts.',
    tone: 'off',
    summary: 'Running',
    href: '/settings/server',
    essentials: 0,
    more: 12,
    operator: true,
  },
]

export const WORKSPACE_ATTENTION: AttentionItem[] = [
  {
    id: 'signin_open',
    tone: 'bad',
    text: 'Anyone with a Google account can sign in.',
    action: 'Restrict to your domain',
    href: '/settings/access#setting-access-domains',
  },
]

export const WORKSPACE_SETUP: SetupStep[] = [
  { id: 'branding', label: 'Name and logo', done: true, href: '/settings/look' },
  { id: 'signin', label: 'Restrict sign-in', done: false, href: '/settings/access' },
  { id: 'spend', label: 'Set a spend limit', done: true, href: '/settings/look' },
]

export const WORKSPACE_HISTORY: HistoryEntry[] = [
  {
    id: '1',
    at: 'Today, 10:42',
    who: 'dana@example.com',
    areaName: 'Look & feel',
    items: ['Instance name: Acme → Acme Analytics'],
  },
  {
    id: '2',
    at: 'Yesterday, 16:05',
    who: 'sam@example.com',
    areaName: 'Sign-in & access',
    items: ['Storage API key: updated'],
  },
]

export function workspaceNav(current: string): AreaNavProps {
  return {
    overviewHref: '/settings',
    historyHref: '/settings/history',
    attentionCount: WORKSPACE_ATTENTION.length,
    current,
    areas: WORKSPACE_AREAS.map((a) => ({
      id: a.id,
      name: a.name,
      href: a.href,
      issues: WORKSPACE_ATTENTION.filter((i) => i.href.startsWith(a.href)).length,
      operator: a.operator,
    })),
  }
}

export function workspaceIndex(data: WorkspaceSettings): SearchEntry[] {
  return data.items.map((i) => ({
    id: i.key,
    title: i.label,
    where: WORKSPACE_AREAS.find((a) => a.id === i.area)?.name ?? i.area,
    help: i.help,
    href: `/settings/${i.area}#setting-${i.key.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}`,
    kind: 'setting',
    essential: i.essential !== null && i.essential !== undefined,
  }))
}
