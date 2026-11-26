import { pluralize } from '../../patterns/pluralize'
import { readsAs, whatYouSee, whoCanOpen } from '../data-app-detail/accessWords'

export interface AccessChipInput {
  visibility: 'private' | 'shared' | 'workspace' | string
  dataIdentity: 'owner' | 'viewer' | 'service_account' | string
  serviceAccountName?: string | null
  serviceAccountActive?: boolean | null
  ownerName: string
  isOwner: boolean
  canManage: boolean
  canEdit?: boolean
  agents?: { enabled: boolean; ready: boolean; allowed: number | null } | null
}

export interface AccessChip {
  text: string
  short: string
  detail: string
  warn: boolean
  section: 'identity' | 'access'
}

function lower(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1)
}

function dataText(app: AccessChipInput): string {
  return lower((app.canEdit ?? app.canManage) ? readsAs(app) : whatYouSee(app))
}

function agentsText(agents: AccessChipInput['agents']): string | null {
  if (!agents) return null
  if (!agents.enabled || !agents.ready) return 'no agents'
  if (agents.allowed === null) return 'all agents'
  return pluralize(agents.allowed, 'agent')
}

export function accessChip(app: AccessChipInput): AccessChip {
  const who = whoCanOpen(app.visibility)
  const parts = [who, dataText(app)]
  const agents = app.canManage ? agentsText(app.agents) : null
  if (agents) parts.push(agents)
  const warn = app.canManage && app.visibility !== 'private' && app.dataIdentity === 'owner'
  const holder = app.isOwner ? 'you' : app.ownerName
  return {
    text: parts.join(' · '),
    short: who,
    detail: warn
      ? `Everyone who can open this app sees the data ${holder} can see.`
      : parts.join(' · '),
    warn,
    section: warn ? 'identity' : 'access',
  }
}
