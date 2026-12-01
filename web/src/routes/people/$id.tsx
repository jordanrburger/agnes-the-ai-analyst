import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { DetailPage } from '../../patterns'
import { personName, type DirectoryPerson } from '../../features/people/model'
import {
  PERSON_LOADING,
  PERSON_NOT_FOUND,
  usePersonDetail,
} from '../../features/people/PersonDetail'
import { useValidatedSearch } from '../../useValidatedSearch'

type PersonSearch = { back?: string }

function validateSearch(raw: Record<string, unknown>): PersonSearch {
  const back = raw.back
  return typeof back === 'string' && /^\/people\/list(\?|$)/.test(back) ? { back } : {}
}

export const Route = createFileRoute('/people/$id')({
  validateSearch,
  component: PersonRoute,
})

function PersonRoute() {
  const { id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const { back } = validateSearch(useValidatedSearch(Route))
  const detail = usePersonDetail(
    id,
    back ? { href: back, label: 'People' } : undefined,
    Boolean(bootstrap.user.is_admin),
  )
  const { data } = detail.query

  useEffect(() => {
    if (data) document.title = `${personName(data)} — People — ${bootstrap.instance.name}`
  }, [data, bootstrap.instance.name])

  return (
    <DetailPage<DirectoryPerson>
      query={{ ...detail.query, refetch: () => void detail.query.refetch() }}
      header={detail.header}
      sections={detail.sections}
      aside={detail.aside}
      loading={PERSON_LOADING}
      notFound={PERSON_NOT_FOUND}
    >
      {detail.dialogs}
    </DetailPage>
  )
}
