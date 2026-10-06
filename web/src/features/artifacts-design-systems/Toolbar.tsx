import { Button } from '@keboola/design'

export function DesignSystemsToolbar({
  count,
  contentSystemsCount,
  onNew,
}: {
  count: number
  contentSystemsCount: number | null
  onNew: () => void
}) {
  return (
    <div className="pub-toolbar">
      <div className="pub-toolbar__tabs">
        <nav className="tab-strip" role="tablist" aria-label="Artifacts sections">
          <a className="tab-strip__item" href="/artifacts" role="tab" aria-selected="false">
            Artifacts
          </a>
          <a
            className="tab-strip__item is-active"
            href="/artifacts/design-systems"
            role="tab"
            aria-selected="true"
          >
            Design systems ({count})
          </a>
          <a
            className="tab-strip__item"
            href="/artifacts/content-systems"
            role="tab"
            aria-selected="false"
          >
            {contentSystemsCount === null
              ? 'Content systems'
              : `Content systems (${contentSystemsCount})`}
          </a>
        </nav>
      </div>
      <div className="pub-toolbar__actions">
        <Button type="button" variant="primary" onClick={onNew}>
          New design system
        </Button>
      </div>
    </div>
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
    <div className="dsg-starter">
      <div className="dsg-starter__copy">
        <h2>Starter design systems</h2>
        {count === null ? (
          <p role="alert">
            Agnes could not check which starter systems you already have. Importing them leaves
            anything you already created untouched.
          </p>
        ) : (
          <p>
            Agnes ships {count} ready-made system{count !== 1 ? 's' : ''} you don't have yet —
            executive report, technical documentation, academic paper and more. Installing them
            leaves anything you already created untouched.
          </p>
        )}
      </div>
      <Button type="button" variant="primary" disabled={busy} onClick={onImport}>
        Import the starter design systems
      </Button>
    </div>
  )
}
