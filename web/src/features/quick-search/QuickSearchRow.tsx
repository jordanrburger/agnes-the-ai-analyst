import { ListRow } from '../../patterns/ListRow'
import { KIND_WORD, type QuickItem } from './model'

interface QuickSearchRowProps {
  id: string
  item: QuickItem
  selected: boolean
  onHover: () => void
  onChoose: () => void
}

export const QuickSearchRow = ({ id, item, selected, onHover, onChoose }: QuickSearchRowProps) => (
  <ListRow
    id={id}
    role="option"
    tabIndex={-1}
    selected={selected}
    title={item.title}
    sub={item.sub || undefined}
    meta={KIND_WORD[item.kind]}
    onMouseMove={onHover}
    onClick={onChoose}
  />
)
