import { AppLink } from '../../patterns'
import type { DataPanel } from './api'

export interface ViewerAuthorsNoteProps {
  authors: DataPanel['viewer_authors']
  pageAdmin: boolean
}

export function ViewerAuthorsNote({ authors, pageAdmin }: ViewerAuthorsNoteProps) {
  if (pageAdmin)
    return (
      <p className="tw:m-0 tw:text-muted-foreground">
        You're an Admin, so you can always choose this. Other authors need to be in the “
        {authors.group}” group.{' '}
        {authors.group_id && (
          <AppLink href={`/admin/access?group=${encodeURIComponent(authors.group_id)}`}>
            Manage group
          </AppLink>
        )}
      </p>
    )
  return (
    <p className="tw:m-0 tw:text-muted-foreground">
      {authors.approved
        ? `You can choose this — you're in the “${authors.group}” group.`
        : `Only members of the “${authors.group}” group and Admins can choose this. Ask an admin to add you.`}
    </p>
  )
}
