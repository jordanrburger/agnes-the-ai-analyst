import { toast } from '../../patterns/toast'

const CURATION = 'memory_domain_curation'

interface CreatedGrant {
  resource_type: string
  resource_id: string
  reaches_nobody?: boolean | null
}

export const domainSharePath = (domainId: string): string =>
  `/admin/access?resource=${encodeURIComponent(`memory_domain:${domainId}`)}`

export const warnUnreachedCuration = (
  created: readonly CreatedGrant[],
  domainName: (domainId: string) => string,
  open: (href: string) => void,
): void => {
  const unreached = created.find(
    (grant) => grant.resource_type === CURATION && grant.reaches_nobody === true,
  )
  if (!unreached) return
  const name = domainName(unreached.resource_id)
  toast.warning(
    `${name} reaches nobody yet. Its domain owners review knowledge that no one receives until you share ${name} with a group.`,
    {
      action: {
        label: `Share ${name}`,
        onClick: () => open(domainSharePath(unreached.resource_id)),
      },
    },
  )
}

export const curatedDomainName = (grantName: string | undefined): string =>
  (grantName ?? 'This domain').replace(/^Curate /, '')
