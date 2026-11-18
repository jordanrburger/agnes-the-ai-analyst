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

export function partFacts(report: { groups: SyncPart; people: SyncPart }, label: string): Fact[] {
  const parts: [string, SyncPart][] = [
    ['Groups', report.groups],
    ['People', report.people],
  ]
  const facts: Fact[] = parts.map(([name, part]) => ({
    label: name,
    value: (
      <>
        <StatusMark quiet tone={partTone(part)} /> {part.summary}
      </>
    ),
  }))
  for (const [, part] of parts)
    if (part.missing_permission)
      facts.push({
        label: 'Grant',
        value: `${part.missing_permission}: ${part.where_to_grant ?? 'in the provider settings'}`,
      })
  for (const [, part] of parts)
    if (part.provider_message)
      facts.push({ label: `In ${label}'s words`, value: part.provider_message })
  return facts
}

export function permissionNotice(row: DirectorySyncProvider): NoteItem | null {
  for (const part of [row.people, row.groups]) {
    if (part.state !== 'missing_permission' && part.state !== 'partial') continue
    const permission = part.missing_permission ?? 'a read permission'
    return {
      id: `adm-dir-sync-${row.provider}`,
      tone: 'warn',
      title: `${row.label}: ${permission} is missing`,
      detail: `${part.without_it ?? part.summary}. Grant it: ${part.where_to_grant ?? `in ${row.label}'s settings`}.`,
      action: { label: 'Open settings', href: settingsHref(row.provider) },
    }
  }
  return null
}
