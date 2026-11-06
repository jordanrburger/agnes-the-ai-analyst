import { Link } from '@keboola/design'
import type { ToolPart } from './model'
import { runFooter } from './steps'
import { notConnectedTarget } from './toolText'

export const StepNotes = ({
  parts,
  live,
  recovered,
  running,
}: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  running: boolean
}) => {
  const connects = parts
    .map((p) => notConnectedTarget(p.result))
    .filter(
      (t, i, all): t is NonNullable<typeof t> =>
        t !== null && all.findIndex((o) => o?.href === t.href) === i,
    )
  const footer = runFooter(
    parts.filter((p) => notConnectedTarget(p.result) === null),
    live,
    recovered,
  )
  return (
    <>
      {!running &&
        connects.map((connect) => (
          <p key={connect.href} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {`${connect.label} isn't connected for you yet. `}
            <Link href={connect.href} target="_blank" rel="noopener">
              {`Connect ${connect.label}`}
            </Link>
          </p>
        ))}
      {footer && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{footer}</p>}
    </>
  )
}
