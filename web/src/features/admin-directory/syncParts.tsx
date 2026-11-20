import { StatusMark, type Fact, type NoteItem, type StatusTone } from '../../patterns'
import { settingsHref, type DirectorySyncProvider, type SyncPart } from './syncModel'

export function partTone(part: SyncPart): StatusTone {
  switch (part.state) {
    case 'ok':
      return 'ready'
    case 'partial':
    case 'missing_permission':
      return 'needs-you'
    case 'error':
      return 'failed'
    case 'off':
      return 'stopped'
    default:
      return 'unavailable'
  }
}

interface PartReport {
  groups: SyncPart
  people?: SyncPart | null
}

function sideFacts(
  parts: [string, SyncPart][],
  label: string,
  text: (part: SyncPart) => string | null | undefined,
): Fact[] {
  const said = parts.flatMap(([name, part]) => {
    const value = text(part)
    return value ? [{ name, value }] : []
  })
  const distinct = [...new Set(said.map((entry) => entry.value))]
  if (distinct.length > 1)
    return said.map(({ name, value }) => ({ label: `${label} (${name})`, value }))
  const both = said.length > 1 ? ` (${said.map((entry) => entry.name).join(' and ')})` : ''
  return distinct.map((value) => ({ label: `${label}${both}`, value }))
}

export function partFacts(report: PartReport, label: string): Fact[] {
  const parts: [string, SyncPart][] = [['groups', report.groups]]
  if (report.people) parts.push(['people', report.people])
  const facts: Fact[] = parts.map(([name, part]) => ({
    label: name === 'groups' ? 'Groups' : 'People',
    value: (
      <>
        <StatusMark quiet tone={partTone(part)} /> {part.summary}
      </>
    ),
  }))
  facts.push(
    ...sideFacts(parts, 'Grant', (part) =>
      part.missing_permission
        ? `${part.missing_permission}: ${part.where_to_grant ?? 'in the provider settings'}`
        : null,
    ),
  )
  facts.push(...sideFacts(parts, `In ${label}'s words`, (part) => part.provider_message))
  return facts
}

function needsYou(part: SyncPart): boolean {
  return part.state === 'missing_permission' || part.state === 'partial'
}

export function neededParts(row: DirectorySyncProvider): SyncPart[] {
  return [row.groups, row.people].filter(needsYou)
}

export function neededPermissions(row: DirectorySyncProvider): string[] {
  const names = [
    ...new Set(neededParts(row).map((part) => part.missing_permission ?? 'a read permission')),
  ]
  return names.filter((name) => !names.some((other) => other !== name && other.includes(name)))
}

export function permissionNotice(row: DirectorySyncProvider): NoteItem | null {
  const parts = neededParts(row)
  if (parts.length === 0) return null
  const byGrant = new Map<string, SyncPart>()
  for (const part of parts)
    byGrant.set(`${part.missing_permission ?? ''}\n${part.where_to_grant ?? ''}`, part)
  const steps = [...byGrant.values()].map(
    (part) =>
      `${part.without_it ?? part.summary.replace(/\.$/, '')}. Grant ${
        part.missing_permission ?? 'the read permission'
      }: ${part.where_to_grant ?? `in ${row.label}'s settings`}.`,
  )
  return {
    id: `adm-dir-sync-${row.provider}`,
    tone: 'warn',
    title: `${row.label} needs ${neededPermissions(row).join(' and ')}`,
    detail: [...new Set(steps)].join(' '),
    action: { label: 'Open settings', href: settingsHref(row.provider) },
  }
}
