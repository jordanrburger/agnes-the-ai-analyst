import { Button, DropdownMenu } from '@keboola/design'
import { ArrowUpDown, ChevronDown, Plus } from '@keboola/design/icons'
import { NEW_ARTIFACT_PATH } from './api'
import { SORT_LABELS, sortOf, type FiltersSearch, type Sort } from './state'

export function NewMenu({ onDesignSystem }: { onDesignSystem: () => void }) {
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="primary" size="small">
          <Plus aria-hidden size={16} />
          New
          <ChevronDown aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        <DropdownMenu.Item asChild>
          <a href={NEW_ARTIFACT_PATH}>Artifact</a>
        </DropdownMenu.Item>
        <DropdownMenu.Item onSelect={onDesignSystem}>Design system</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export function SortMenu({
  search,
  compact = false,
  onPatch,
}: {
  search: FiltersSearch
  compact?: boolean
  onPatch: (next: Partial<FiltersSearch>) => void
}) {
  const current = sortOf(search)
  const sorts: Sort[] = search.q
    ? ['relevance', 'updated', 'created', 'title']
    : ['updated', 'created', 'title']
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Sort by ${SORT_LABELS[current]}`}
        >
          <ArrowUpDown aria-hidden size={16} />
          <span>
            {compact ? null : 'Sort: '}
            <span className="tw:font-semibold">{SORT_LABELS[current]}</span>
          </span>
          <ChevronDown aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        <DropdownMenu.RadioGroup<Sort> value={current} onValueChange={(v) => onPatch({ sort: v })}>
          {sorts.map((s) => (
            <DropdownMenu.RadioItem key={s} value={s} indicator="check" closeOnSelect>
              {SORT_LABELS[s]}
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
