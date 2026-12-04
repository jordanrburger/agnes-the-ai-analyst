import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useAdminBrainPage } from '../../features/knowledge/brainHome'
import { DetailPage } from '../../patterns'

export const Route = createFileRoute('/admin/brain')({
  component: AdminBrainRoute,
})

function AdminBrainRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const page = useAdminBrainPage(api, bootstrap)

  useEffect(() => {
    document.title = `Brain — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return <DetailPage {...page} />
}
