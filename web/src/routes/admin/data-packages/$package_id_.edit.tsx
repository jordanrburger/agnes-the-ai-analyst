import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../../patterns'
import { usePackageBuilder } from '../../../features/data-package-builder/usePackageBuilder'

export const Route = createFileRoute('/admin/data-packages/$package_id_/edit')({
  component: EditDataPackageRoute,
})

function EditDataPackageRoute() {
  const { api } = Route.useRouteContext()
  const { package_id } = Route.useParams()
  const { shell, primaryAction, packageName } = usePackageBuilder(api, package_id)
  return (
    <BuilderShell
      {...shell}
      header={{
        title: packageName ? `Edit ${packageName}` : 'Edit data package',
        back: {
          href: `/admin/data-packages/${encodeURIComponent(package_id)}`,
          label: packageName ?? 'Package',
        },
        primaryAction,
      }}
    />
  )
}
