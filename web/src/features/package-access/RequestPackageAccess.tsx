import { Button } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { packageAccessApi, type PackageAccessRequest } from './api'
import { RequestAccessDialog } from './RequestAccessDialog'
import { RequestStateLine } from './RequestStateLine'

export function RequestPackageAccess({
  api,
  slug,
  destination,
  initial,
}: {
  api: ApiClient
  slug: string
  destination: 'url' | 'webhook'
  initial?: PackageAccessRequest | null
}) {
  const client = useMemo(() => packageAccessApi(api), [api])
  const [open, setOpen] = useState(false)
  const [created, setCreated] = useState<PackageAccessRequest | null>(initial ?? null)
  return (
    <>
      {created ? <RequestStateLine request={created} /> : null}
      {!created || created.status === 'declined' ? (
        <Button variant="primary" onClick={() => setOpen(true)}>
          Request access
        </Button>
      ) : null}
      {open ? (
        <RequestAccessDialog
          slug={slug}
          packageName={slug}
          destination={destination}
          tables={[]}
          preselected={[]}
          client={client}
          onRequested={(result) => setCreated(result.request)}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </>
  )
}
