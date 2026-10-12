import { Label, Select, TextInput } from '@keboola/design'
import {
  ExclusiveFacetFilter,
  FacetChips,
  FacetFilter,
  FacetToggle,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { SORT_OPTIONS, statusFacet } from './filter'
import type { ChatRow, ChatsList, ChatSort, ChatStatus } from './types'

export interface ChatsToolbarProps {
  list: ChatsList | undefined
  rows: ChatRow[]
  facets: Facet<ChatRow>[]
  status: ChatStatus
  onStatusChange: (status: ChatStatus) => void
  pinnedOnly: boolean
  onPinnedOnlyChange: (on: boolean) => void
  sharedOnly: boolean
  onSharedOnlyChange: (on: boolean) => void
  selection: FacetSelection
  onSelectionChange: (next: FacetSelection) => void
  sort: ChatSort
  onSortChange: (sort: ChatSort) => void
}

export function ChatsToolbar(props: ChatsToolbarProps) {
  const menu = useFacetMenu()
  const counts = props.list?.counts
  return (
    <>
      <ExclusiveFacetFilter
        facet={statusFacet(counts)}
        value={props.status}
        onChange={(next) => props.onStatusChange(next as ChatStatus)}
        compact
      />
      {counts?.pinned ? (
        <FacetToggle
          label="Pinned only"
          pressed={props.pinnedOnly}
          onChange={props.onPinnedOnlyChange}
          count={counts.pinned}
        />
      ) : null}
      {counts?.shared ? (
        <FacetToggle
          label="Shared only"
          pressed={props.sharedOnly}
          onChange={props.onSharedOnlyChange}
          count={counts.shared}
        />
      ) : null}
      {props.facets.length > 0 ? (
        <FacetFilter
          label="Filter chats"
          facets={props.facets}
          rows={props.rows}
          selection={props.selection}
          onChange={props.onSelectionChange}
          menu={menu}
          counts
        />
      ) : null}
      <div className="tw:ml-auto tw:w-52">
        <Select
          aria-label={`Sort chats ${SORT_OPTIONS.find((o) => o.value === props.sort)?.label ?? ''}`}
          sizing="medium"
          items={SORT_OPTIONS}
          value={props.sort}
          onValueChange={(value) => props.onSortChange(value as ChatSort)}
        />
      </div>
      <div className="tw:order-last tw:basis-full">
        <FacetChips
          facets={props.facets}
          selection={props.selection}
          onChange={props.onSelectionChange}
          onEdit={menu.openAt}
          clearAll
        />
      </div>
    </>
  )
}

export function RenameField({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <>
      <Label htmlFor="chat-rename">Conversation name</Label>
      <TextInput
        id="chat-rename"
        value={value}
        onValueChange={onChange}
        placeholder="Conversation name"
        autoComplete="off"
      />
    </>
  )
}
