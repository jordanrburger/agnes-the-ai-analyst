import { Button } from '@keboola/design'

export interface LoadMoreProps {
  loading: boolean
  onClick: () => void
}

export function LoadMore({ loading, onClick }: LoadMoreProps) {
  return (
    <div className="tw:flex tw:justify-center tw:p-3">
      <Button type="button" variant="secondary" isLoading={loading} onClick={onClick}>
        Load more
      </Button>
    </div>
  )
}
