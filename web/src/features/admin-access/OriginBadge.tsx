import { Badge, Tooltip, TooltipProvider } from '@keboola/design'
import { listOriginLabel, originLabel, ownedLabel, type GroupOrigin } from './groups'

export function OriginBadge({ group, full = false }: { group: GroupOrigin; full?: boolean }) {
  const origin = full ? originLabel(group) : listOriginLabel(group)
  if (!origin) return null
  const owner = ownedLabel(group)
  const badge = <Badge color="gray-inverse">{origin}</Badge>
  if (!owner) return badge
  return (
    <TooltipProvider>
      <Tooltip tooltip={owner} placement="top">
        {badge}
      </Tooltip>
    </TooltipProvider>
  )
}
