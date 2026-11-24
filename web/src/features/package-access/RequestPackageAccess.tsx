import { Button } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { packageAccessApi, type PackageAccessCreated } from './api'
import { RequestAccessDialog } from './RequestAccessDialog'
import { RequestStateLine } from './RequestStateLine'

export function RequestPackageAccess({
  api,
  slug,
  destination,
}: {
  api: ApiClient
  slug: string
  destination: 'url' | 'webhook'
}) {
  const client = useMemo(() => packageAccessApi(api), [api])
  const [open, setOpen] = useState(false)
  const [created, setCreated] = useState<PackageAccessCreated | null>(null)
  return (
    <>
      <Button variant="primary" onClick={() => setOpen(true)}>
        Request access
      </Button>
      {created ? <RequestStateLine request={created.request} /> : null}
      {open ? (
        <RequestAccessDialog
          slug={slug}
          packageName={`the ${slug} data package`}
          destination={destination}
          tables={[]}
          preselected={[]}
          client={client}
          onRequested={setCreated}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </>
  )
}
