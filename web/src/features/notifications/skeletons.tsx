import { StateView } from '../../patterns/StateView'

export function ListSkeleton({ phone = false }: { phone?: boolean }) {
  return (
    <div data-list-skeleton style={{ padding: phone ? 12 : '8px 18px' }}>
      <StateView state="loading" message="Loading the Inbox…" />
    </div>
  )
}

export function PaneSkeleton() {
  return (
    <div data-pane-skeleton className="tw:py-5 tw:px-6">
      <StateView state="loading" message="Loading…" />
    </div>
  )
}

export function InboxSkeleton() {
  return (
    <div data-page-skeleton style={{ display: 'flex', height: '100dvh' }}>
      <div
        style={{
          flex: '0 1 400px',
          minWidth: 0,
          display: 'flex',
          flexDirection: 'column',
          borderRight: '1px solid var(--ds-border)',
        }}
      >
        <ListSkeleton />
      </div>
    </div>
  )
}
