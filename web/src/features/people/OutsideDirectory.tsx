import { useQuery } from '@tanstack/react-query'
import { DetailPage, ListRow, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { peopleKey, searchAll, type PeopleSearchAll } from './api'
import { personHref, rowName } from './model'
import { PersonFace } from './PeopleTable'
import { NOT_IN_DIRECTORY } from './UnitTreePane'

export function OutsideDirectory({ backHref }: { backHref?: string }) {
  const search = {}
  const query = useQuery({
    queryKey: [...peopleKey(search), 'all'],
    queryFn: () => searchAll(search),
  })
  return (
    <DetailPage<PeopleSearchAll>
      query={{ ...query, refetch: () => void query.refetch() }}
      header={(data) => {
        const outside = data.items.filter((row) => row.kind === 'person' && !row.in_directory)
        return {
          title: NOT_IN_DIRECTORY,
          subtitle: `${pluralize(outside.length, 'account')} the directory does not know yet. They get a unit and a manager with the next import or directory sync.`,
          back: backHref ? { href: backHref, label: 'Units' } : undefined,
        }
      }}
      sections={(data) => {
        const outside = data.items.filter((row) => row.kind === 'person' && !row.in_directory)
        return [
          {
            id: 'people',
            title: 'People',
            frame: false,
            body:
              outside.length > 0 ? (
                <>
                  {outside.map((row) => (
                    <ListRow
                      key={row.key}
                      href={personHref(row.email ?? row.key)}
                      mark={
                        <PersonFace
                          person={{ name: row.name, email: row.email ?? row.key }}
                          size={32}
                        />
                      }
                      size="large"
                      title={rowName(row)}
                      sub={row.email ?? undefined}
                    />
                  ))}
                  {data.more > 0 && (
                    <ListRow
                      interactive={false}
                      muted
                      title={`Read the first ${formatNumber(data.items.length)} of ${formatNumber(data.total)} people.`}
                    />
                  )}
                </>
              ) : (
                <StateView state="empty" message="Everyone with an account is in the directory." />
              ),
          },
        ]
      }}
      loading="Loading the people outside the directory…"
      notFound={<StateView state="not_found" message="The people list could not be read." />}
    />
  )
}
