import { Badge } from '@keboola/design'
import { AppLink } from '../../patterns'
import type { AccessChip as AccessChipModel } from './accessSummary'

export function AccessChip({ chip, href }: { chip: AccessChipModel; href: string | null }) {
  const badge = (
    <Badge variant="pill" color={chip.warn ? 'amber-inverse' : 'gray-inverse'}>
      {chip.text}
    </Badge>
  )
  if (!href) {
    return (
      <span className="tw:inline-flex tw:shrink-0" title={chip.detail}>
        {badge}
      </span>
    )
  }
  return (
    <AppLink
      href={href}
      className="tw:inline-flex tw:shrink-0 tw:no-underline"
      title={chip.detail}
      aria-label={chip.detail === chip.text ? chip.text : `${chip.text}. ${chip.detail}`}
    >
      {badge}
    </AppLink>
  )
}
