import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { DetailPage } from '../../patterns'
import {
  PREPARED_NUMBERS_KEY,
  preparedNumbersApi,
} from '../../features/prepared-numbers/api'
import { OffForAll, PreparedList } from '../../features/prepared-numbers/PreparedList'

export const Route = createFileRoute('/me/prepared-numbers')({
  component: PreparedNumbersRoute,
})

function PreparedNumbersRoute() {
  const { api: client, bootstrap } = Route.useRouteContext()
  const queryClient = useQueryClient()
  const api = useMemo(() => preparedNumbersApi(client), [client])
  const list = useQuery({ queryKey: PREPARED_NUMBERS_KEY, queryFn: api.list })
  const brand = bootstrap.instance.brand || bootstrap.instance.name

  useEffect(() => {
    document.title = `Reports kept ready — ${brand}`
  }, [brand])

  const refresh = () => void queryClient.invalidateQueries({ queryKey: PREPARED_NUMBERS_KEY })

  return (
    <DetailPage
      query={list}
      loading="Loading your reports…"
      failed={humanError(list.error)}
      notFound={list.error instanceof ApiError && list.error.status === 404}
      header={(data) => ({
        title: 'Reports kept ready with this sign-in',
        subtitle: `${brand} keeps your numbers of these reports encrypted and prepares them each working-day morning with your own sign-in. Only you can see them.`,
        back: { href: '/settings/connections', label: 'Connections' },
        secondaryAction: (
          <OffForAll
            disabled={!data.items.length}
            onConfirm={async () => {
              await api.offForAll()
              refresh()
            }}
          />
        ),
      })}
      sections={(data) => [
        {
          id: 'reports',
          title: 'Reports',
          body: <PreparedList items={data.items} onOff={api.off} onChanged={refresh} />,
        },
      ]}
    />
  )
}
