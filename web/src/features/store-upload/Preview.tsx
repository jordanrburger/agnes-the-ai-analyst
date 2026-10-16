import { Link } from '@keboola/design'
import { StateView } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import type { PackagePreview } from './api'
import type { Details, Listing } from './Sections'
import { TYPES, componentIssue, listingPath, type EntityType } from './model'

export interface PreviewProps {
  type: EntityType | null
  pkg: PackagePreview | null
  details: Details
  listing: Listing
  owner: string
}

export function Preview({ type, pkg, details, listing, owner }: PreviewProps) {
  if (!pkg)
    return (
      <StateView
        state="empty"
        message={
          <>
            <strong>Nothing to show yet</strong> Choose a type, drop a ZIP and read it. The listing
            appears here as the marketplace will show it.
          </>
        }
      />
    )
  const typeLabel = TYPES.find((option) => option.value === type)?.label ?? pkg.type
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <BuilderItem title={details.title || 'Untitled'}>
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          {typeLabel}
          {listing.category && ` · ${listing.category}`} · {listingPath(details.name, owner)}
        </p>
        {details.tagline && <p className="tw:m-0 tw:font-medium">{details.tagline}</p>}
        <p className="tw:m-0 tw:whitespace-pre-wrap">
          {details.description || 'No description yet.'}
        </p>
      </BuilderItem>
      {pkg.components.length > 0 && (
        <BuilderItem title="What the package holds">
          <ul className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:pl-0 tw:list-none">
            {pkg.components.map((component) => (
              <li key={component.file}>
                <span aria-hidden>{component.ok ? '✓' : '✗'}</span>{' '}
                <strong>{component.name ?? component.file}</strong>{' '}
                <span className="tw:text-xs tw:text-muted-foreground">
                  {component.type} · {component.file}
                </span>
                {component.ok && component.description && (
                  <p className="tw:m-0 tw:text-sm">{component.description}</p>
                )}
                {!component.ok && component.issues.length > 0 && (
                  <ul className="tw:m-0 tw:pl-4 tw:text-sm">
                    {component.issues.slice(0, 3).map((issue, index) => (
                      <li key={index}>{componentIssue(issue)}</li>
                    ))}
                  </ul>
                )}
                {!component.ok && (
                  <Link href={`/store/examples#${component.type}`}>
                    See {component.type} example
                  </Link>
                )}
              </li>
            ))}
          </ul>
        </BuilderItem>
      )}
      {pkg.field_issues.length > 0 && (
        <BuilderItem title="Fix before uploading">
          <ul className="tw:m-0 tw:pl-4 tw:text-sm">
            {pkg.field_issues.map((issue) => (
              <li key={`${issue.field}-${issue.code}`}>
                <strong>{issue.field}</strong> {issue.message}
              </li>
            ))}
          </ul>
        </BuilderItem>
      )}
    </div>
  )
}
