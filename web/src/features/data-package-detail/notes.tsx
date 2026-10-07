import type { ReactNode } from 'react'
import { Note } from '../../patterns'
import type { PackageOverview } from './types'

const editHref = (packageId: string) => `/admin/data-packages/${encodeURIComponent(packageId)}/edit`

export function packageNotes(overview: PackageOverview): ReactNode {
  const { package: pkg, tables, sharing, preview, group } = overview
  return (
    <>
      {preview && (
        <Note
          id="apd-preview-note"
          tone="neutral"
          action={{
            label: `Re-check ${preview.name} →`,
            href: preview.back_href,
            variant: 'secondary',
          }}
        >
          <b>Fixing access for {preview.name}</b>
          {preview.groups.length > 0 && (
            <>
              {' '}
              — their groups: <b>{preview.groups.join(', ')}</b>
            </>
          )}
          . Share this package with one of them, then re-check the preview.
        </Note>
      )}
      {!preview && group && (
        <Note
          id="apd-group-note"
          tone="neutral"
          action={{ label: `Back to ${group.name} →`, href: group.back_href, variant: 'secondary' }}
        >
          Opened from <b>{group.name}</b>'s access. Sharing below shows every group this package
          reaches; {group.name} is marked.
        </Note>
      )}
      {tables.length === 0 && (
        <Note
          tone="warn"
          action={{ label: '+ Add tables', href: editHref(pkg.id), variant: 'primary' }}
        >
          <b>This package carries no tables</b> — a package is what an analyst receives, and an
          empty one delivers nothing however it is shared.
        </Note>
      )}
      {sharing.length === 0 && (
        <Note
          id="apd-unshared-note"
          tone="warn"
          action={{ label: '+ Share with a group', href: editHref(pkg.id), variant: 'primary' }}
        >
          <b>Shared with nobody</b> — no analyst can see this package. Grant it to a group and it
          appears in their Library.
        </Note>
      )}
    </>
  )
}
