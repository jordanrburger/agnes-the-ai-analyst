import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ShareDialog } from '../share-dialog/ShareDialog'
import type { LinkCollaborators, ShareOwner } from '../share-dialog/model'
import { CollaboratorsEditor, useCollaborators } from './collaborators'
import type { DataAppCollaborator, DataAppDetail } from './types'

export type DataAppShareTarget = Pick<
  DataAppDetail,
  'slug' | 'name' | 'is_draft' | 'my_role' | 'owner_name' | 'owner_email'
>

const savedCollaborators = (rows: DataAppCollaborator[]): LinkCollaborators => ({
  people: rows.filter((r) => r.type === 'user').length,
  groups: rows
    .filter((r) => r.type === 'group')
    .map((r) => ({ id: r.id, name: r.label ?? r.name ?? r.id })),
})

const appOwner = (app: DataAppShareTarget): ShareOwner => ({
  name: app.owner_name || app.owner_email,
  you: app.my_role === 'owner',
})

export function DataAppShareDialog({
  api,
  app,
  linkUrl,
  onClose,
  onSaved,
}: {
  api: ApiClient
  app: DataAppShareTarget
  linkUrl: string | null
  onClose: () => void
  onSaved: () => void
}) {
  const draft = Boolean(app.is_draft)
  const collaborators = useCollaborators(api, app.slug, !draft && Boolean(linkUrl))
  const linkCollaborators = useMemo(
    () => (collaborators.data ? savedCollaborators(collaborators.data.collaborators ?? []) : null),
    [collaborators.data],
  )
  return (
    <ShareDialog
      api={api}
      request={{
        resourceType: 'data_app',
        resourceId: app.slug,
        title: app.name,
        linkUrl,
        linkCollaborators,
        linkOwner: appOwner(app),
      }}
      onClose={onClose}
      onDeclinesSeen={() => undefined}
      extra={draft ? undefined : <CollaboratorsEditor api={api} slug={app.slug} />}
      onSaved={onSaved}
    />
  )
}
