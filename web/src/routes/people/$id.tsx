import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { DetailPage } from '../../patterns'
import { personName, type DirectoryPerson } from '../../features/people/model'
import {
  PERSON_LOADING,
  PERSON_NOT_FOUND,
  usePersonDetail,
} from '../../features/people/PersonDetail'

export const Route = createFileRoute('/people/$id')({
  component: PersonRoute,
})

function PersonRoute() {
  const { id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const detail = usePersonDetail(id)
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
