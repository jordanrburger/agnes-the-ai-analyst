import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../../patterns'
import { usePackageBuilder } from '../../../features/data-package-builder/usePackageBuilder'

export const Route = createFileRoute('/admin/data-packages/new')({
  component: NewDataPackageRoute,
})

function NewDataPackageRoute() {
  const { api } = Route.useRouteContext()
  const { shell, primaryAction } = usePackageBuilder(api)
  return (
    <BuilderShell
      {...shell}
      header={{
        title: 'New data package',
        back: { href: '/admin/data-packages', label: 'Data packages' },
        primaryAction,
      }}
    />
  )
}
