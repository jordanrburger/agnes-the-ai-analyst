import { Fragment } from 'react'
import { AppLink, FactList, Timestamp, type DetailSection, type Fact } from '../../patterns'
import { personHref, personName, unitHref, type DirectoryPerson } from './model'

const SYNC_PROVIDERS: Record<string, string> = {
  entra: 'Microsoft Entra ID',
  okta: 'Okta',
  google: 'Google Workspace',
}

export function fieldSourceWord(source: string): string {
  if (source === 'admin') return 'an admin edit'
  if (source.startsWith('sync:')) {
    const provider = source.slice('sync:'.length)
    return `${SYNC_PROVIDERS[provider] ?? provider} sync`
  }
  return `the ${source} import`
}

const SOURCED_FIELDS: readonly (readonly [string, string])[] = [
  ['name', 'name'],
  ['unit', 'unit'],
  ['title', 'title'],
  ['manager_email', 'manager'],
]

function andList(words: readonly string[]): string {
  if (words.length < 2) return words.join('')
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
}

export function sourceLine(
  sources: Readonly<Record<string, string | null | undefined>>,
): string | undefined {
  const groups = new Map<string, string[]>()
  for (const [key, word] of SOURCED_FIELDS) {
    const source = sources[key]
    if (!source || source === 'account') continue
    groups.set(source, [...(groups.get(source) ?? []), word])
  }
  if (groups.size === 0) return undefined
  if (groups.size === 1) return `From ${fieldSourceWord([...groups.keys()][0] ?? '')}`
  const line = [...groups]
    .map(([source, words]) => `${andList(words)} from ${fieldSourceWord(source)}`)
    .join('; ')
  return line.charAt(0).toUpperCase() + line.slice(1)
}

export function UnitLinks({
  path,
  hrefOf = unitHref,
}: {
  path: readonly string[]
  hrefOf?: (path: readonly string[]) => string
}) {
  return (
    <>
      {path.map((level, index) => (
        <Fragment key={path.slice(0, index + 1).join('/')}>
          {index > 0 && ' / '}
          <AppLink href={hrefOf(path.slice(0, index + 1))}>{level}</AppLink>
        </Fragment>
      ))}
    </>
  )
}

function facts(person: DirectoryPerson): Fact[] {
  if (!person.in_directory) return [{ label: 'Directory', value: 'Not in the directory' }]
  const path = person.unit_path ?? (person.unit ? [person.unit] : [])
  const list: Fact[] = []
  const sources = person.field_sources ?? {}
  if (path.length > 0)
    list.push({
      label: 'Unit',
      value: <UnitLinks path={path} />,
    })
  if (person.title)
    list.push({
      label: 'Title',
      value: person.title,
    })
  if (person.manager)
    list.push({
      label: 'Reports to',
      value: (
        <AppLink href={personHref(person.manager.email)}>{personName(person.manager)}</AppLink>
      ),
    })
  list.push({
    label: 'Email',
    value: <AppLink href={`mailto:${person.email}`}>{person.email}</AppLink>,
  })
  if (person.backup)
    list.push({
      label: 'Backup for their agents',
      value: <AppLink href={personHref(person.backup.email)}>{personName(person.backup)}</AppLink>,
    })
  else if (person.agents.length > 0)
    list.push({ label: 'Backup for their agents', value: 'Nobody yet' })
  if (person.updated_at)
    list.push({ label: 'Last changed', value: <Timestamp value={person.updated_at} /> })
  const source = sourceLine(sources)
  if (source) list.push({ label: 'Source', value: source })
  return list
}

export function personFacts(person: DirectoryPerson): DetailSection[] {
  return [
    {
      id: 'facts',
      title: '',
      body: <FactList facts={facts(person)} layout="columns" label="About this person" />,
    },
  ]
}
