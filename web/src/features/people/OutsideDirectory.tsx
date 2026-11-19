import { useQuery } from '@tanstack/react-query'
import { DetailPage, ListRow, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { peopleKey, searchAll, SEARCH_EVERY_BOUND, type PeopleSearchAll } from './api'
import { personHref, rowName, type PeopleSearchRow } from './model'
import { PersonFace } from './PeopleTable'
import { PeopleSearchRows } from './QuickFilter'
import { NOT_IN_DIRECTORY } from './UnitTreePane'

const SEARCH = {}

const PEOPLE = { one: 'person', other: 'people' }

const outside = (row: PeopleSearchRow) => row.kind === 'person' && !row.in_directory

const AFTER_SYNC = 'They get a unit and a manager with the next import or directory sync.'

function subtitle(data: PeopleSearchAll, count: number): string {
  if (data.more === 0)
    return `${pluralize(count, 'account')} the directory does not know yet. ${AFTER_SYNC}`
  return `Accounts the directory does not know yet, ${formatNumber(count)} of them among the first ${formatNumber(data.items.length)} of ${formatNumber(data.total)} people. ${AFTER_SYNC}`
}

export function OutsideDirectory({ backHref }: { backHref?: string }) {
  const query = useQuery({
    queryKey: [...peopleKey(SEARCH), 'all', SEARCH_EVERY_BOUND],
    queryFn: () => searchAll(SEARCH, SEARCH_EVERY_BOUND),
  })
  return (
    <DetailPage<PeopleSearchAll>
      query={{ ...query, refetch: () => void query.refetch() }}
      header={(data) => ({
        title: NOT_IN_DIRECTORY,
        subtitle: subtitle(data, data.items.filter(outside).length),
        back: backHref ? { href: backHref, label: 'Units' } : undefined,
      })}
      sections={(data) => [
        {
          id: 'people',
          title: 'People',
          frame: false,
          body:
            data.more === 0 && !data.items.some(outside) ? (
              <StateView state="empty" message="Everyone with an account is in the directory." />
            ) : (
              <PeopleSearchRows
                loaded={data}
                query={SEARCH}
                pick={outside}
                bound={SEARCH_EVERY_BOUND}
                urlParam="outside"
                noun={PEOPLE}
                searchText={(row) => [rowName(row), row.email ?? '']}
                nothingFound="Nobody outside the directory matches your search."
                partialNote={
                  <ListRow
                    interactive={false}
                    muted
                    title={`Read the first ${formatNumber(data.items.length)} of ${formatNumber(data.total)} people. Search to find anyone after them.`}
                  />
                }
              >
                {(rows) =>
                  rows.map((row) => (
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
                  ))
                }
              </PeopleSearchRows>
            ),
        },
      ]}
      loading="Loading the people outside the directory…"
      notFound={<StateView state="not_found" message="The people list could not be read." />}
    />
  )
}
