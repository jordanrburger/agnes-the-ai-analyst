import { createElement } from 'react'
import type { AttentionItem, SetupStep } from '../SettingsOverview'
import { StepKindIcon } from '../stepKind'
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
    emptyLabel: 'any domain',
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

const MODEL_CHOICES = [
  { value: 'claude-haiku-5-5', label: 'Claude Haiku 5.5', description: 'From the main service' },
  { value: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5', description: 'From the main service' },
  { value: 'claude-opus-5-5', label: 'Claude Opus 5.5', description: 'From the main service' },
  { value: 'open-large', label: 'open-large', description: 'From router' },
  { value: 'open-small', label: 'open-small', description: 'From router' },
  {
    value: 'gpt-5-mini',
    label: 'gpt-5-mini',
    unavailable: 'Turn on “Run AI calls on any provider” under Advanced settings first.',
  },
  {
    value: 'retired-model',
    label: 'retired-model',
    unavailable: 'No provider serves this model now.',
  },
]

export const TOOL_ITEMS: SettingItem[] = [
  {
    ...base,
    key: 'access.agent_tools',
    area: 'access',
    group: 'Agents',
    control: 'chips',
    label: 'Tools the agent may use',
    help: 'Search by name or by what a tool does. A group name picks every tool in it.',
    kind: 'list',
    options: [
      {
        value: 'catalog',
        label: 'catalog',
        description: 'List all tables available to you.',
        group: 'Data',
        groupIcon: createElement(StepKindIcon, { kind: 'data' }),
      },
      {
        value: 'query',
        label: 'query',
        description: 'Run a SQL query against your data.',
        group: 'Data',
        groupIcon: createElement(StepKindIcon, { kind: 'data' }),
      },
      {
        value: 'artifact_update',
        label: 'artifact_update',
        description: 'Can change data · Publish a new version of an artifact.',
        group: 'Artifacts',
        groupIcon: createElement(StepKindIcon, { kind: 'artifacts' }),
      },
      {
        value: 'admin_jobs_list',
        label: 'admin_jobs_list',
        description: 'List jobs on the job queue.',
        group: 'Admin tools',
      },
    ],
    value: ['catalog'],
    defaultValue: [],
    emptyLabel: 'none',
  },
]

export const MODEL_ITEMS: SettingItem[] = [
  {
    ...base,
    key: 'models.answer',
    area: 'models',
    group: 'Models',
    essential: 1,
    control: 'model',
    pickOnly: true,
    label: 'Model for answers',
    help: 'Only the listed models can be saved, so there is no field to type another one.',
    kind: 'text',
    options: [
      { value: 'claude-sonnet-5-5', label: 'Automatic', description: 'Picks a model per message.' },
      { value: 'open-large', label: 'open-large', description: 'From router' },
      {
        value: 'gpt-5-mini',
        label: 'gpt-5-mini',
        unavailable: 'Turn on “Run AI calls on any provider” under Advanced settings first.',
      },
    ],
    value: 'claude-sonnet-5-5',
    defaultValue: 'claude-sonnet-5-5',
  },
  {
    ...base,
    key: 'models.engine',
    area: 'models',
    group: 'Models',
    essential: 2,
    label: 'Model for the other engine',
    help: 'Read-only: this engine takes its model from the server.',
    kind: 'readonly',
    value: 'Set by whoever runs the server',
    defaultValue: null,
  },
  {
    ...base,
    key: 'models.choice',
    area: 'models',
    group: 'Choice',
    control: 'checks',
    allowNone: true,
    label: 'Models people can choose',
    help: 'More than six options get a filter. An unavailable model can still be unticked.',
    kind: 'list',
    options: MODEL_CHOICES,
    value: ['claude-sonnet-5-5', 'retired-model'],
    defaultValue: [],
  },
  {
    ...base,
    key: 'models.effort',
    area: 'models',
    group: 'Choice',
    label: 'Reasoning effort',
    kind: 'select',
    options: [
      { value: 'low', label: 'Low' },
      { value: 'medium', label: 'Medium' },
      { value: 'high', label: 'High' },
      { value: 'max', label: 'Max', unavailable: 'This model takes low, medium or high.' },
    ],
    value: 'low',
    defaultValue: 'low',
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
