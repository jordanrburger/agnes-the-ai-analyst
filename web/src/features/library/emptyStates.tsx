import { AppLink } from '../../patterns'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { UPLOAD_LABEL, type Dialog } from './addMenu'
import type { LibraryPage } from './types'

const actions = (children: ReactNode) => (
  <span className="tw:mt-2 tw:flex tw:flex-wrap tw:justify-center tw:gap-2">{children}</span>
)

export interface EmptyArgs {
  data: LibraryPage | undefined
  isAdmin: boolean
  emptyLibrary: boolean
  openDialog: (dialog: Dialog) => void
  headerUploads: boolean
}

export function emptyMessage({
  data,
  isAdmin,
  emptyLibrary,
  openDialog,
  headerUploads,
}: EmptyArgs): ReactNode {
  const upload = (variant: 'primary' | 'secondary') =>
    data?.add_menu.upload && !headerUploads ? (
      <Button type="button" variant={variant} onClick={() => openDialog({ type: 'upload' })}>
        {UPLOAD_LABEL}
      </Button>
    ) : null
  if (!emptyLibrary) return 'Nothing in this view yet.'
  if (data?.load_errors.length)
    return (
      <>
        Your library could not be loaded. Nothing could be read just now, so this list is empty, but
        your library may not be. Reload to try again; if it keeps happening, tell an admin.
        {actions(
          <Button type="button" variant="primary" onClick={() => window.location.reload()}>
            Reload
          </Button>,
        )}
      </>
    )
  if (data?.grantable_exists)
    return isAdmin ? (
      <>
        Nothing has been shared with you yet. This workspace does hold content, and data packages,
        memory and plugins reach people through a grant. You are that admin: grant a group on the
        access page, then check the result on the person's page in People.
        {actions(
          <>
            <Button asChild variant="primary">
              <AppLink href="/admin/access">Grant access</AppLink>
            </Button>
            <Button asChild variant="secondary">
              <AppLink href="/admin/users">Check a person's access</AppLink>
            </Button>
          </>,
        )}
      </>
    ) : (
      <>
        Nothing has been shared with you yet. This workspace does hold content, but it reaches you
        through a grant. Ask an admin to grant your group what you need.
        {actions(upload('secondary'))}
      </>
    )
  return (
    <>
      Your library is empty. Upload files or build a skill to get started. Everything you make lands
      here, ready to share.
      {actions(upload('primary'))}
    </>
  )
}
