import { Badge } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { ResourceChip } from '../../patterns/ResourceChip'
import type { ReachLine } from './reachLine'

export const ReachLineView = ({ line }: { line: ReachLine }) => {
  if (line.kind === 'none') return null
  if (line.kind === 'note') {
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {line.text}
        {line.link && (
          <>
            {' '}
            <AppLink href={line.link.href} className="tw:text-primary">
              {line.link.label}
            </AppLink>
          </>
        )}
      </p>
    )
  }
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-1.5 tw:text-sm tw:text-muted-foreground">
      {line.lead && <span>{line.lead}</span>}
      {line.items.map((item) => (
        <ResourceChip key={item.name} kind={item.kind} name={item.name} size="sm" />
      ))}
      {line.more > 0 && <span>and {line.more} more</span>}
      {line.marks.map((mark) => (
        <Badge key={mark} variant="pill" color="amber-inverse">
          {mark}
        </Badge>
      ))}
    </div>
  )
}
