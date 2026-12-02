import { connectionNote, toolsPreview, type Connection, type MarketplaceItem } from './ingredients'
import { RowText } from './IngredientRow'

export const TYPE_COLOR = {
  plugin: 'blue-inverse',
  skill: 'purple-inverse',
  agent: 'teal-inverse',
} as const

export function PluginRowBody({ item }: { item: MarketplaceItem }) {
  return item.description ? <RowText>{item.description}</RowText> : null
}

export function ConnectionRowBody({ connection }: { connection: Connection }) {
  const note = connectionNote(connection)
  return (
    <>
      <RowText>{toolsPreview(connection)}</RowText>
      {note && <RowText>{note}</RowText>}
    </>
  )
}
