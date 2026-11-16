import { ListRow } from '../../patterns'
import { personHref, personName, type DirectoryPerson, type DirectoryPersonCard } from './model'
import { PersonFace } from './PeopleTable'
import { ShowMoreRow, useShowMore } from './ShowMore'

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
  colleagues = [],
  onPick,
}: {
  person: DirectoryPerson
  colleagues?: readonly DirectoryPersonCard[]
  onPick?: (email: string) => void
}) {
  const reports = useShowMore(person.reports, SHOWN)
  const peers = useShowMore(colleagues, SHOWN)
  return (
    <>
      {person.manager && <PersonRow card={person.manager} role="Reports to" onPick={onPick} />}
      {reports.shown.map((report) => (
        <PersonRow key={report.email} card={report} onPick={onPick} />
      ))}
      <ShowMoreRow {...reports} singular="more report" />
      {peers.shown.map((colleague) => (
        <PersonRow key={colleague.email} card={colleague} role="Same manager" onPick={onPick} />
      ))}
      <ShowMoreRow {...peers} singular="more colleague" />
      {!person.manager && person.reports.length === 0 && (
        <ListRow interactive={false} muted title="No manager and nobody reports to them." />
      )}
    </>
  )
}
