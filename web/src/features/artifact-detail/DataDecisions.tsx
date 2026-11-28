import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { AllowData } from '../data-approvals/AllowData'
import { RevokeApproval } from '../data-approvals/RevokeApproval'
import type { SharingGrant } from './sharing'
import type { UseArtifactSharing } from './useArtifactSharing'

export function DataDecisions({ api, sharing }: { api: ApiClient; sharing: UseArtifactSharing }) {
  return (
    <>
      {sharing.allowing && (
        <AllowData
          target={sharing.allowing}
          busy={sharing.busy}
          otherChanges={sharing.dirty}
          onClose={sharing.stopAllowing}
          onAllow={(write) => void sharing.allowData(write)}
        />
      )}
      <RevokeApproval
        api={api}
        target={sharing.revoking}
        onClose={sharing.stopRevoking}
        onRevoked={() => void sharing.afterRevoke()}
      />
    </>
  )
}

export function RevokeDataButton({
  sharing,
  grant,
}: {
  sharing: UseArtifactSharing
  grant: SharingGrant
}) {
  const revoke = sharing.revokeOf(grant)
  if (!revoke) return null
  return (
    <Button
      variant="invisible"
      size="small"
      aria-label={`Revoke the data approval of ${grant.name}`}
      disabled={sharing.busy}
      disabledReason={sharing.busy ? 'Wait until saving finishes.' : undefined}
      onClick={revoke}
    >
      Revoke data…
    </Button>
  )
}
