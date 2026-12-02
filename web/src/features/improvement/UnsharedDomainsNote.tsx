import { Note, type NoteAction } from '../../patterns'
import { useCanOpenAccess } from './access'
import { autopilotOn } from './autopilot'
import { accessPath, type SharedWith } from './format'
import type { Domain } from './types'
import { joinNames, unsharedDomains } from './unshared'
import { pluralWord } from '../../patterns/pluralize'

const shareActions = (domains: readonly Domain[]): NoteAction[] =>
  domains.map((domain) => ({ label: `Share ${domain.name}`, href: accessPath(domain.id) }))

export const UnsharedDomainsNote = ({
  rows,
  domains,
}: {
  rows: readonly { shared_with: SharedWith }[]
  domains: readonly Domain[]
}) => {
  const canOpenAccess = useCanOpenAccess()
  const unshared = unsharedDomains(rows, domains)
  const count = unshared.domains.length
  if (count === 0 || autopilotOn()) return null
  const names = joinNames(unshared.domains.map((domain) => domain.name))
  const them = pluralWord(count, 'it', 'them')
  const fix = canOpenAccess
    ? `Share ${them} with a group on Access`
    : `Ask an admin to share ${them} with a group on Access`
  const adminsOnly = unshared.adminsOnlyCount
  const consequence =
    adminsOnly > 0
      ? `${adminsOnly} waiting ${pluralWord(adminsOnly, 'proposal reaches', 'proposals reach')} only admins because of this. `
      : ''
  return (
    <Note
      tone="warn"
      id="improvement-unshared-domains"
      heading={`${names} ${pluralWord(count, "isn't", "aren't")} shared with any group`}
      actions={canOpenAccess ? shareActions(unshared.domains) : undefined}
    >
      {`${consequence}${fix}.`}
    </Note>
  )
}
