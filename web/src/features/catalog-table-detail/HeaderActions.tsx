import { Button } from '@keboola/design'

export interface HeaderActionsProps {
  tableName: string
  canChat: boolean
  onPreview: () => void
}

export function HeaderActions({ tableName, canChat, onPreview }: HeaderActionsProps) {
  const ask = `Show me a sample of the ${tableName} table and what I can query from it.`
  return (
    <>
      <Button type="button" variant="outline" onClick={onPreview}>
        Preview data
      </Button>
      {canChat && <a href={`/chat?q=${encodeURIComponent(ask)}`}>Ask Agnes</a>}
    </>
  )
}
