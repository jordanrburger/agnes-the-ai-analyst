import { ListRow } from '../../patterns'
import { personHref, personName, type DirectoryPerson, type DirectoryPersonCard } from './model'
import { PersonFace } from './PeopleTable'
import { QuickFilterRows } from './QuickFilter'

const SHOWN = 5

const cardText = (card: DirectoryPersonCard) => [card.name ?? '', card.email, card.title ?? '']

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
  showManager = true,
  colleaguesFailed = false,
  onRetryColleagues,
}: {
  person: DirectoryPerson
  colleagues?: readonly DirectoryPersonCard[]
  onPick?: (email: string) => void
  showManager?: boolean
  colleaguesFailed?: boolean
  onRetryColleagues?: () => void
}) {
  return (
    <>
      {showManager && person.manager && (
        <PersonRow card={person.manager} role="Reports to" onPick={onPick} />
      )}
      <QuickFilterRows
        rows={person.reports}
        noun={{ one: 'report', other: 'reports' }}
        initialCount={SHOWN}
        searchText={cardText}
        nothingFound="Nobody reporting to them matches."
      >
        {(visible) =>
          visible.map((report) => <PersonRow key={report.email} card={report} onPick={onPick} />)
        }
      </QuickFilterRows>
      {colleaguesFailed && (
        <ListRow
          muted
          title="Colleagues could not be loaded."
          sub={onRetryColleagues ? 'Try again' : undefined}
          onClick={onRetryColleagues}
        />
      )}
      <QuickFilterRows
        rows={colleagues}
        noun={{ one: 'colleague', other: 'colleagues' }}
        initialCount={SHOWN}
        searchText={cardText}
        nothingFound="No colleague matches."
      >
        {(visible) =>
          visible.map((colleague) => (
            <PersonRow key={colleague.email} card={colleague} role="Same manager" onPick={onPick} />
          ))
        }
      </QuickFilterRows>
      {showManager && !person.manager && person.reports.length === 0 && (
        <ListRow interactive={false} muted title="No manager and nobody reports to them." />
      )}
    </>
  )
}
