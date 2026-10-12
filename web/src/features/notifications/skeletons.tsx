import { Skeleton } from '@keboola/design'

const ROWS = 6

function Bar({ width, height = 'xxs' }: { width: string; height?: 'xxs' | 'xs' | 'md' | 'lg' }) {
  return (
    <div style={{ width, maxWidth: '100%' }}>
      <Skeleton height={height} />
    </div>
  )
}

export function ListSkeleton({ phone = false }: { phone?: boolean }) {
  return (
    <div role="status" aria-busy="true" aria-label="Loading" data-list-skeleton>
      {Array.from({ length: ROWS }, (_, index) => (
        <div
          key={index}
          data-skeleton-row
          style={{
            display: 'grid',
            gridTemplateColumns: '28px minmax(0, 1fr)',
            minHeight: 54,
            margin: '0 6px 2px',
            padding: phone ? 12 : '8px 12px',
            boxSizing: 'border-box',
          }}
        >
          <div style={{ width: 28, height: 28, borderRadius: 8, overflow: 'hidden' }}>
            <Skeleton height="xl" />
          </div>
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              minWidth: 0,
              paddingLeft: 12,
              paddingTop: 3,
            }}
          >
            <Bar width={`${72 - (index % 3) * 10}%`} />
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div style={{ flex: '1 1 auto' }}>
                <Bar width={`${55 + (index % 2) * 15}%`} />
              </div>
              <div style={{ width: 24 }}>
                <Skeleton height="xxs" />
              </div>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

export function PaneSkeleton() {
  return (
    <div
      role="status"
      aria-busy="true"
      aria-label="Loading"
      data-pane-skeleton
      style={{ display: 'flex', flexDirection: 'column', gap: 16, padding: '20px 24px' }}
    >
      <Bar width="55%" height="lg" />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <Bar width="100%" />
        <Bar width="92%" />
        <Bar width="64%" />
      </div>
      <Bar width="120px" height="md" />
    </div>
  )
}

export function InboxSkeleton() {
  return (
    <div role="status" data-page-skeleton style={{ display: 'flex', height: '100dvh' }}>
      <span className="tw:sr-only">Loading the Inbox…</span>
      <div
        aria-hidden="true"
        style={{
          flex: '0 1 400px',
          minWidth: 0,
          display: 'flex',
          flexDirection: 'column',
          borderRight: '1px solid var(--ds-border)',
        }}
      >
        <div style={{ borderBottom: '1px solid var(--ds-border)' }}>
          <div style={{ display: 'flex', alignItems: 'center', height: 44, padding: '0 18px' }}>
            <Bar width="56px" height="xs" />
          </div>
          <div style={{ display: 'flex', gap: 8, padding: '0 18px 10px' }}>
            <Bar width="76px" height="md" />
            <Bar width="64px" height="md" />
          </div>
        </div>
        <ListSkeleton />
      </div>
    </div>
  )
}
