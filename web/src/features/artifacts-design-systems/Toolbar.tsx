import { Alert, Button } from '@keboola/design'
import { SectionTabs } from '../../patterns'

export function DesignSystemsTabs({
  count,
  contentSystemsCount,
}: {
  count: number | null
  contentSystemsCount: number | null
}) {
  return (
    <SectionTabs
      items={[
        { label: 'Artifacts', href: '/artifacts', active: false },
        {
          label: count === null ? 'Design systems' : `Design systems (${count})`,
          href: '/artifacts/design-systems',
          active: true,
        },
        {
          label:
            contentSystemsCount === null
              ? 'Content systems'
              : `Content systems (${contentSystemsCount})`,
          href: '/artifacts/content-systems',
          active: false,
        },
      ]}
    />
  )
}

export function StarterSystemsCallout({
  count,
  busy,
  onImport,
}: {
  count: number | null
  busy: boolean
  onImport: () => void
}) {
  return (
    <Alert
      variant="info"
      title="Starter design systems"
      actions={
        <Button type="button" variant="primary" disabled={busy} onClick={onImport}>
          Import the starter design systems
        </Button>
      }
    >
      {count === null ? (
        <p role="alert">
          Agnes could not check which starter systems you already have. Importing them leaves
          anything you already created untouched.
        </p>
      ) : (
        <p>
          Agnes ships {count} ready-made system{count !== 1 ? 's' : ''} you don't have yet —
          executive report, technical documentation, academic paper and more. Installing them leaves
          anything you already created untouched.
        </p>
      )}
    </Alert>
  )
}
