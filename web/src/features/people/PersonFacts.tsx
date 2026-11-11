import { Fragment } from 'react'
import { AppLink, FactList, Timestamp, type DetailSection, type Fact } from '../../patterns'
import { personHref, personName, unitHref, type DirectoryPerson } from './model'

const SOURCE_WORDS: Record<string, string> = {
  import: 'HR export',
  sync: 'Directory sync',
  admin: 'Admin edit',
  self: 'Self',
}

export function sourceWord(source: string): string {
  return SOURCE_WORDS[source] ?? source
}

export function UnitLinks({ path }: { path: readonly string[] }) {
  return (
    <>
      {path.map((level, index) => (
        <Fragment key={path.slice(0, index + 1).join('/')}>
          {index > 0 && ' / '}
          <AppLink href={unitHref(path.slice(0, index + 1))}>{level}</AppLink>
        </Fragment>
      ))}
    </>
  )
}

function facts(person: DirectoryPerson): Fact[] {
  if (!person.in_directory) return [{ label: 'Directory', value: 'Not in the directory' }]
  const path = person.unit_path ?? (person.unit ? [person.unit] : [])
  const list: Fact[] = []
  if (path.length > 0) list.push({ label: 'Unit', value: <UnitLinks path={path} /> })
  list.push({
    label: 'Email',
    value: <AppLink href={`mailto:${person.email}`}>{person.email}</AppLink>,
  })
  if (person.source)
    list.push({
      label: 'Source',
      value: (
        <>
          {sourceWord(person.source)}
          {person.updated_at && (
            <>
              {' · '}
              <Timestamp value={person.updated_at} />
            </>
          )}
        </>
      ),
    })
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
