import { ListRow } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { personHref, personName, type DirectoryPerson, type DirectoryPersonCard } from './model'
import { PersonFace } from './PeopleTable'

const SHOWN = 5

function PersonRow({
  card,
  role,
  onPick,
}: {
  card: DirectoryPersonCard
  role?: string
  onPick?: (email: string) => void
}) {
  const sub = [role, card.title].filter(Boolean).join(' · ') || undefined
  const shared = {
    size: 'large' as const,
    mark: <PersonFace person={card} size={32} />,
    title: personName(card),
    sub,
  }
  if (onPick) return <ListRow {...shared} onClick={() => onPick(card.email)} />
  return <ListRow {...shared} href={personHref(card.email)} />
}

export function PersonTeam({
  person,
  onPick,
}: {
  person: DirectoryPerson
  onPick?: (email: string) => void
}) {
  const hidden = person.reports.length - SHOWN
  return (
    <>
      {person.manager && <PersonRow card={person.manager} role="Reports to" onPick={onPick} />}
      {person.reports.slice(0, SHOWN).map((report) => (
        <PersonRow key={report.email} card={report} onPick={onPick} />
      ))}
      {hidden > 0 && (
        <ListRow interactive={false} muted title={`${pluralize(hidden, 'more report')}`} />
      )}
      {!person.manager && person.reports.length === 0 && (
        <ListRow interactive={false} muted title="No manager and nobody reports to them." />
      )}
    </>
  )
}
