import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ShareDialog } from '../share-dialog/ShareDialog'
import type { LinkCollaborators } from '../share-dialog/model'
import { CollaboratorsEditor, useCollaborators } from './collaborators'
import type { DataAppCollaborator } from './types'

export interface DataAppShareTarget {
  slug: string
  name: string
  is_draft?: boolean | null
}

const savedCollaborators = (rows: DataAppCollaborator[]): LinkCollaborators => ({
  people: rows.filter((r) => r.type === 'user').length,
  groups: rows.filter((r) => r.type === 'group').map((r) => r.label ?? r.name ?? r.id),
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
      }}
      onClose={onClose}
      onDeclinesSeen={() => undefined}
      extra={draft ? undefined : <CollaboratorsEditor api={api} slug={app.slug} />}
      onSaved={onSaved}
    />
  )
}
