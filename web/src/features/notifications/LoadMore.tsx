import { Button } from '@keboola/design'

export function LoadMore({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <div className="tw:mt-2 tw:flex tw:justify-center">
      <Button
        type="button"
        variant="secondary"
        size="small"
        aria-disabled={busy}
        onClick={() => {
          if (!busy) onClick()
        }}
      >
        {busy ? 'Loading…' : 'Load more'}
      </Button>
    </div>
  )
}
