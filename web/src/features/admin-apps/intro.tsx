import { KpiTiles, TimeRange, type KpiTile } from '../../patterns'
import { WINDOWS, type AdminAppRow } from './api'

function count(value: number): string {
  return value.toLocaleString('en-US')
}

function tiles(apps: AdminAppRow[], windowTitle: string): KpiTile[] {
  const measured = apps.filter((app) => app.opens_total !== null && app.opens_total !== undefined)
  const opens = measured.reduce((sum, app) => sum + (app.opens_total ?? 0), 0)
  const active = measured.filter((app) => (app.opens_total ?? 0) > 0).length
  return [
    { label: 'Opens', value: count(opens), footnote: windowTitle },
    {
      label: 'Apps opened',
      value: count(active),
      footnote: `of ${count(measured.length)} measured`,
    },
    {
      label: 'Not opened',
      value: count(measured.length - active),
      footnote: windowTitle,
    },
  ]
}

export function AppsIntro({
  apps,
  days,
  onDays,
}: {
  apps: AdminAppRow[] | undefined
  days: string
  onDays: (next: string) => void
}) {
  const title = WINDOWS.find((w) => w.value === days)?.title ?? ''
  const measured = apps?.some((app) => app.opens_total !== null && app.opens_total !== undefined)
  return (
    <>
      <TimeRange label="Window" value={days} options={[...WINDOWS]} onChange={onDays} />
      {apps && measured && (
        <KpiTiles label="Opens in the selected window" tiles={tiles(apps, title)} columns={3} />
      )}
    </>
  )
}
