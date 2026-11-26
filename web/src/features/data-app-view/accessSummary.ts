import { pluralize } from '../../patterns/pluralize'
import { SHARING_LABEL } from '../../patterns/sharing'

export interface AccessChipInput {
  visibility: 'private' | 'shared' | 'workspace' | string
  dataIdentity: 'owner' | 'viewer' | 'service_account' | string
  serviceAccountName?: string | null
  ownerName: string
  isOwner: boolean
  canManage: boolean
  agents?: { enabled: boolean; ready: boolean; allowed: number | null } | null
}

export interface AccessChip {
  text: string
  short: string
  detail: string
  warn: boolean
  section: 'identity' | 'access'
}

function whoText(app: AccessChipInput): string {
  if (app.visibility === 'workspace') return SHARING_LABEL.everyone
  if (app.visibility === 'shared') return SHARING_LABEL.groups
  if (app.isOwner || app.canManage) return SHARING_LABEL.private
  return `Only ${app.ownerName}`
}

function dataText(app: AccessChipInput): string {
  if (app.dataIdentity === 'viewer')
    return app.canManage ? "reads with each person's access" : 'you see your own data'
  if (app.dataIdentity === 'service_account')
    return app.canManage
      ? `reads as ${app.serviceAccountName || 'a service account'}`
      : 'shared read-only data'
  if (app.canManage) return app.isOwner ? 'reads as you' : `reads as ${app.ownerName}`
  return `you see ${app.ownerName}'s data`
}

function agentsText(agents: AccessChipInput['agents']): string | null {
  if (!agents) return null
  if (!agents.enabled || !agents.ready) return 'no agents'
  if (agents.allowed === null) return 'all agents'
  return pluralize(agents.allowed, 'agent')
}

export function accessChip(app: AccessChipInput): AccessChip {
  const who = whoText(app)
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
