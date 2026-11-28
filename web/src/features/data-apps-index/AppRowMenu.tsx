import { Button } from '@keboola/design'
import { EllipsisIcon } from '@keboola/design/icons'
import type { ApiClient } from '../../api/client'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { appDetailsHref } from '../artifacts-filters/appRows'
import type { ArtifactRowData } from '../artifacts-filters/types'
import { useDataAppHeaderActions } from '../data-app-detail/headerActions'
import type { DataAppRow } from './types'

export function AppRowMenu({
  api,
  row,
  canManage,
  canDiscuss,
  trashEnabled,
  shareLink,
}: {
  api: ApiClient
  row: ArtifactRowData
  canManage: boolean
  canDiscuss: boolean
  trashEnabled: boolean
  shareLink: boolean
}) {
  const app = row.app as DataAppRow
  const actions = useDataAppHeaderActions(
    api,
    app.slug,
    app,
    canManage,
    canDiscuss,
    trashEnabled,
    shareLink,
    false,
    true,
  )
  const items: OverflowMenuItem[] = [
    ...(row.url ? [{ label: 'Open in new tab', href: row.url, external: true }] : []),
    { label: canManage ? 'Open settings' : 'Open details', href: appDetailsHref(app) },
    ...(actions?.menu ?? []),
  ]
  return (
    <>
      <OverflowMenu
        label={`Actions for ${row.title}`}
        items={items}
        trigger={
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Actions for ${row.title}`}
          >
            <EllipsisIcon aria-hidden size={16} />
          </Button>
        }
      />
      {actions?.dialog}
    </>
  )
}
