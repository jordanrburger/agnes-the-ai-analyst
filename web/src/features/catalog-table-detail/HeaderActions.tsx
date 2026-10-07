import { Button } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'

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
      {canChat && (
        <Button asChild variant="primary">
          <a className="page-header__action-button" href={`/chat?q=${encodeURIComponent(ask)}`}>
            <SparklesIcon className="tw:size-4" aria-hidden="true" />
            Ask Agnes
          </a>
        </Button>
      )}
    </>
  )
}
