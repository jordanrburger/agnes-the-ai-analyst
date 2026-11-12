import { Link } from '@keboola/design'
import { CopyValue } from '../../patterns'
import type { ShareLink } from './model'

const LABEL: Record<string, string> = {
  reader: 'Reader',
  review: 'Review',
  presentation: 'Presentation',
  raw: 'Raw',
}

export function ShareLinks({ links }: { links: ShareLink[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {links.map((link) => (
        <div key={link.label} className="tw:flex tw:items-center tw:gap-2">
          <div className="tw:min-w-0 tw:flex-1">
            <CopyValue label={`${LABEL[link.label] ?? link.label} link`} value={link.url} />
          </div>
          <Link href={link.url}>Open</Link>
        </div>
      ))}
    </div>
  )
}
