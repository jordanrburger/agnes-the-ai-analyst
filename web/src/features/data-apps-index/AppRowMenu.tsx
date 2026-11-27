import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { EllipsisIcon } from '@keboola/design/icons'
import type { ApiClient } from '../../api/client'
import { AppLink, type OverflowMenuItem } from '../../patterns'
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
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  const entry = (item: OverflowMenuItem) =>
    item.href ? (
      <DropdownMenu.Item key={item.label} asChild>
        <AppLink href={item.href} external={item.external}>
          {item.label}
        </AppLink>
      </DropdownMenu.Item>
    ) : (
      <DropdownMenu.Item key={item.label} onSelect={item.onSelect}>
        {item.label}
      </DropdownMenu.Item>
    )
  return (
    <>
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`Actions for ${row.title}`}
          >
            <EllipsisIcon aria-hidden size={16} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end" data-row-activate-ignore>
          {safe.map(entry)}
          {danger.length > 0 && <DropdownMenu.Separator />}
          {danger.map(entry)}
        </DropdownMenu.Content>
      </DropdownMenu>
      {actions?.dialog}
    </>
  )
}
