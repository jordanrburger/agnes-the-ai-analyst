import { Fragment, type ReactNode } from 'react'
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

function Sourced({ children, source }: { children: ReactNode; source?: string }) {
  if (!source) return <>{children}</>
  return (
    <>
      {children}
      {` · from ${fieldSourceWord(source)}`}
    </>
  )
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
  if (sources.name && sources.name !== 'account')
    list.push({ label: 'Name from', value: fieldSourceWord(sources.name) })
  if (path.length > 0)
    list.push({
      label: 'Unit',
      value: (
        <Sourced source={sources.unit}>
          <UnitLinks path={path} />
        </Sourced>
      ),
    })
  if (person.title)
    list.push({
      label: 'Title',
      value: <Sourced source={sources.title}>{person.title}</Sourced>,
    })
  if (person.manager)
    list.push({
      label: 'Reports to',
      value: (
        <Sourced source={sources.manager_email}>
          <AppLink href={personHref(person.manager.email)}>{personName(person.manager)}</AppLink>
        </Sourced>
      ),
    })
  list.push({
    label: 'Email',
    value: <AppLink href={`mailto:${person.email}`}>{person.email}</AppLink>,
  })
  if (person.updated_at)
    list.push({ label: 'Last changed', value: <Timestamp value={person.updated_at} /> })
  if (person.backup)
    list.push({
      label: 'Backup for their agents',
      value: <AppLink href={personHref(person.backup.email)}>{personName(person.backup)}</AppLink>,
    })
  else if (person.agents.length > 0)
    list.push({ label: 'Backup for their agents', value: 'Nobody yet' })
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
