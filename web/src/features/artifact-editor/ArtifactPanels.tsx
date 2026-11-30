import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AccessExtras } from '../artifact-detail/AccessExtras'
import { ShareRequests } from '../artifact-detail/ShareRequests'
import { KEYS, artifactDetailApi } from '../artifact-detail/api'
import { SettingsSheet } from '../artifact-viewer/settings/SettingsSheet'
import { VIEWER_KEYS, viewerApi } from '../artifact-viewer/api'
import { ShareDialog } from '../share-dialog/ShareDialog'

export type ArtifactPanel = { kind: 'share' } | { kind: 'settings'; target: string } | null

export function ArtifactPanels({
  client,
  artifactId,
  title,
  me,
  canManage,
  onRename,
  open,
  onOpen,
}: {
  client: ApiClient
  artifactId: string
  title: string
  me: string
  canManage: boolean
  onRename: () => void
  open: ArtifactPanel
  onOpen: (next: ArtifactPanel) => void
}) {
  const queryClient = useQueryClient()
  const bootstrap = useRouteContext({ from: '__root__' }).bootstrap
  const detailClient = useMemo(() => artifactDetailApi(client), [client])
  const [extraDirty, setExtraDirty] = useState(false)
  const detail = useQuery({
    queryKey: KEYS.detail(artifactId),
    queryFn: () => detailClient.detail(artifactId),
    enabled: open?.kind === 'share',
  })
  const ownerView = useQuery({
    queryKey: VIEWER_KEYS.artifact(artifactId),
    queryFn: () => viewerApi(client, artifactId).artifact(),
    enabled: open?.kind === 'share',
  })
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId), exact: true }),
      queryClient.invalidateQueries({ queryKey: ['artifact-viewer', artifactId] }),
      queryClient.invalidateQueries({ queryKey: KEYS.contentsPages(artifactId) }),
    ])
  const closeShare = () => {
    setExtraDirty(false)
    onOpen(null)
  }
  if (open?.kind === 'settings')
    return (
      <SettingsSheet
        api={client}
        id={artifactId}
        me={me}
        target={open.target}
        onClose={() => onOpen(null)}
        onShare={() => onOpen({ kind: 'share' })}
        onRename={onRename}
      />
    )
  if (open?.kind === 'share' && detail.data) {
    const artifact = detail.data
    return (
      <ShareDialog
        api={client}
        request={{
          resourceType: 'artifact',
          resourceId: artifactId,
          title: title || artifact.title || 'Untitled artifact',
          editPeople: true,
          linkUrl: artifact.share_url ?? artifact.url ?? null,
          linkPassword: Boolean(artifact.has_password),
          publicLinks: bootstrap.artifacts?.public_links !== false,
          linkOwner: {
            name: ownerView.data?.viewer?.owner_name ?? '',
            you: !!bootstrap.user.id && artifact.owner_user_id === bootstrap.user.id,
          },
          linkTitle: title || artifact.title || 'Untitled artifact',
        }}
        extraDirty={extraDirty}
        lead={
          canManage
            ? (controls) => (
                <ShareRequests client={detailClient} artifactId={artifactId} controls={controls} />
              )
            : undefined
        }
        findPeople={detailClient.searchPeople}
        onClose={closeShare}
        onDeclinesSeen={() => undefined}
        onSaved={() => void refresh()}
        extra={(people) => (
          <AccessExtras
            client={detailClient}
            artifact={artifact}
            brand={bootstrap.instance.name}
            publicLinks={bootstrap.artifacts?.public_links !== false}
            people={people}
            onDirtyChange={setExtraDirty}
          />
        )}
      />
    )
  }
  return null
}
