import type { PickerItem, PickerKind } from '../../patterns'
import type { AccessOverview, GroupMember, OverviewGrant, OverviewGroup, UnitFields } from './api'
import {
  buildSections,
  groupName,
  isTiered,
  kindGlyph,
  resourceKey,
  takesEveryone,
  type Holder,
  type ResourceRow,
} from './model'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const SYNC_LABEL: Record<string, string> = {
  'system:google-sync': 'Synced from Google',
  'system:microsoft-sync': 'Synced from Microsoft',
  'system:okta-sync': 'Synced from Okta',
  'system:sharepoint-acl-sync': 'Synced from SharePoint',
}

export const OWNED_TERM = 'Owned'
export const DIRECTORY_TERM = 'Directory'

export type AccessGroup = OverviewGroup & UnitFields

const MEMBER_SOURCE: Record<string, string> = {
  admin: 'Added by an admin',
  google_sync: 'Synced from Google Workspace',
  microsoft_sync: 'Synced from Microsoft Entra ID',
  okta_sync: 'Synced from Okta',
  owner: 'Added by the group owner',
  keboola_sync: 'Synced from Keboola',
  system_seed: 'System-managed',
  instance_yaml: 'Listed in instance.yaml',
  super_admin: 'Added by a super admin',
  cli_break_glass: 'Added on the server',
  auto: 'Everyone is a member',
  directory: 'Follows the directory',
}

export type GroupOrigin = Partial<
  Pick<OverviewGroup, 'is_google_managed' | 'created_by' | 'owner_id' | 'owner' | 'is_system'>
> &
  UnitFields

export function syncLabel(group: GroupOrigin): string | null {
  if (group.is_google_managed) return SYNC_LABEL['system:google-sync'] ?? null
  return SYNC_LABEL[group.created_by ?? ''] ?? null
}

export function ownedLabel(group: GroupOrigin): string | null {
  return group.owner_id ? `${OWNED_TERM} by ${group.owner || 'an admin'}` : null
}

function directoryLabel(group: GroupOrigin): string | null {
  return group.unit_path && group.unit_path.length > 0 ? DIRECTORY_TERM : null
}

export function listOriginLabel(group: GroupOrigin): string | null {
  return (
    directoryLabel(group) ??
    syncLabel(group) ??
    (group.owner_id ? OWNED_TERM : null) ??
    (group.is_system ? 'System' : null)
  )
}

export function originLabel(group: GroupOrigin): string | null {
  return (
    directoryLabel(group) ??
    syncLabel(group) ??
    ownedLabel(group) ??
    (group.is_system ? 'System' : null)
  )
}

export function isSynced(group: OverviewGroup): boolean {
  return syncLabel(group) !== null
}

export function canRename(group: OverviewGroup): boolean {
  return !group.is_system && !isSynced(group)
}

export function canEditMembers(group: AccessGroup): boolean {
  return (
    !group.is_everyone &&
    !isSynced(group) &&
    !group.super_admin_only &&
    directoryLabel(group) === null
  )
}

export function isAdminGroup(group: OverviewGroup): boolean {
  return group.is_system && group.name === 'Admin'
}

export function isSuperAdminGroup(group: OverviewGroup): boolean {
  return group.is_system && group.name === 'Super Admin'
}

export function memberSource(member: GroupMember): string {
  return MEMBER_SOURCE[member.source] ?? member.source
}

export function orderedGroups(groups: OverviewGroup[]): OverviewGroup[] {
  const rank = (g: OverviewGroup) => (g.is_everyone ? 0 : g.is_system ? 2 : 1)
  return [...groups].sort((a, b) => rank(a) - rank(b) || groupName(a).localeCompare(groupName(b)))
}

export interface GroupGrant {
  key: string
  row: ResourceRow
  holder: Holder
}

export interface GroupGrants {
  changeHere: GroupGrant[]
  setElsewhere: GroupGrant[]
  dangling: GroupGrant[]
}

function rowsByKey(overview: AccessOverview): Map<string, ResourceRow> {
  return new Map(
    buildSections(overview)
      .flatMap((s) => s.rows)
      .map((row) => [row.key, row]),
  )
}

export function holderIn(row: ResourceRow, group: OverviewGroup): Holder | undefined {
  return row.holders.find((h) =>
    group.is_everyone
      ? h.everyone || h.grant.group_id === group.id
      : h.grant.group_id === group.id && !h.everyone,
  )
}

export function isEveryoneScoped(grant: OverviewGrant): boolean {
  return grant.audience === 'everyone' || grant.scope === 'everyone'
}

function belongsTo(grant: OverviewGrant, group: OverviewGroup): boolean {
  return group.is_everyone
    ? isEveryoneScoped(grant) || grant.group_id === group.id
    : grant.group_id === group.id && !isEveryoneScoped(grant)
}

function plainHolder(grant: OverviewGrant): Holder {
  return {
    grant,
    everyone: isEveryoneScoped(grant),
    name: '',
    members: null,
    tier: grant.requirement === 'required' ? 'required' : 'available',
    managed: null,
    changeable: grant.section !== 'set_elsewhere',
  }
}

function typeWords(type: string): string {
  const words = type.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1) + 's'
}

function unlistedRow(grant: OverviewGrant, holder: Holder, name: string | undefined): ResourceRow {
  const description =
    grant.dangling_status === 'missing'
      ? 'Nothing on this instance answers to this id, and never did. No restore will bring it back.'
      : grant.dangling_status
        ? 'Deleted. The grant is kept so the delete can be undone; restoring it brings this back.'
        : ''
  return {
    key: resourceKey(grant.resource_type, grant.resource_id),
    type: grant.resource_type,
    typeDisplay: typeWords(grant.resource_type),
    typeDescription: '',
    family: '',
    id: grant.resource_id,
    name: name ?? grant.resource_id,
    description,
    owner: '',
    blockName: '',
    canRequire: true,
    holders: [holder],
  }
}

export function grantsOf(overview: AccessOverview, group: OverviewGroup): GroupGrants {
  const rows = rowsByKey(overview)
  const out: GroupGrants = { changeHere: [], setElsewhere: [], dangling: [] }
  for (const grant of overview.grants) {
    if (!belongsTo(grant, group)) continue
    const listed = rows.get(resourceKey(grant.resource_type, grant.resource_id))
    const holder = listed?.holders.find((h) => h.grant.id === grant.id) ?? plainHolder(grant)
    const row =
      listed && !grant.dangling_status
        ? listed
        : unlistedRow(
            grant,
            holder,
            overview.grant_names?.[resourceKey(grant.resource_type, grant.resource_id)],
          )
    const item = { key: grant.id, row, holder }
    if (grant.dangling_status) out.dangling.push(item)
    else if (grant.section === 'set_elsewhere') out.setElsewhere.push(item)
    else out.changeHere.push(item)
  }
  return out
}

export function grantCount(overview: AccessOverview, group: OverviewGroup): number {
  const grants = grantsOf(overview, group)
  return grants.changeHere.length + grants.setElsewhere.length
}

export function pickerKinds(
  overview: AccessOverview,
  search: (type: string, term: string) => Promise<PickerItem[]>,
): PickerKind[] {
  const capabilitiesFirst = [...overview.resources].sort(
    (a, b) => Number(b.family === 'capability') - Number(a.family === 'capability'),
  )
  return capabilitiesFirst.map((resource) => {
    const items: PickerItem[] = resource.blocks.flatMap((block) =>
      (Array.isArray(block.items) ? (block.items as Record<string, unknown>[]) : []).map(
        (item) => ({
          id: String(item.resource_id ?? ''),
          kind: resource.type_key,
          name: String(item.name ?? item.resource_id ?? ''),
          meta:
            resource.type_key === 'agent' &&
            typeof item.owner_email === 'string' &&
            item.owner_email
              ? item.owner_email
              : typeof block.name === 'string' && block.name
                ? block.name
                : undefined,
          keywords: [item.slug, item.owner_email, item.resource_id].filter(Boolean).join(' '),
        }),
      ),
    )
    const searchOnly = resource.type_key === 'corpus_file'
    return {
      key: resource.type_key,
      label: resource.type_display,
      glyph: kindGlyph(resource.type_key),
      ...(searchOnly ? { search: (term: string) => search(resource.type_key, term) } : { items }),
    }
  })
}

function grantsOn(overview: AccessOverview, item: PickerItem): OverviewGrant[] {
  return overview.grants.filter((g) => g.resource_type === item.kind && g.resource_id === item.id)
}

export function unavailableFor(overview: AccessOverview, group: OverviewGroup) {
  return (item: PickerItem): string | null => {
    const grants = grantsOn(overview, item)
    if (grants.some((g) => belongsTo(g, group))) return 'Already granted'
    if (group.is_everyone && !takesEveryone(item.kind)) return 'Cannot be given to everyone'
    if (!isTiered(item.kind) && grants.some(isEveryoneScoped)) return 'Everyone already has this'
    return null
  }
}

export function heldBy(overview: AccessOverview, group: OverviewGroup) {
  return (item: PickerItem): boolean => {
    const grants = grantsOn(overview, item)
    return (
      grants.some((g) => belongsTo(g, group)) ||
      (!isTiered(item.kind) && grants.some(isEveryoneScoped))
    )
  }
}

export function notRequirable(overview: AccessOverview): Set<string> {
  const out = new Set<string>()
  for (const resource of overview.resources) {
    if (resource.type_key !== 'store_entity') continue
    for (const block of resource.blocks) {
      const items = Array.isArray(block.items) ? (block.items as Record<string, unknown>[]) : []
      for (const item of items)
        if (item.can_require === false)
          out.add(resourceKey('store_entity', String(item.resource_id ?? '')))
    }
  }
  return out
}

export function memberTotal(group: OverviewGroup, accountTotal: number): number {
  return group.is_everyone ? accountTotal : group.member_count
}

export function membersText(group: OverviewGroup, accountTotal: number): string {
  const n = memberTotal(group, accountTotal)
  return pluralize(n, 'member')
}

export function loses(n: number): string {
  return pluralWord(n, 'loses', 'lose')
}
