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
            gridTemplateColumns: '12px 28px minmax(0, 1fr)',
            minHeight: 54,
            margin: '0 6px 2px',
            padding: phone ? 12 : '8px 12px 8px 6px',
            boxSizing: 'border-box',
          }}
        >
          <span aria-hidden />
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
