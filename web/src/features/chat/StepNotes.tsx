import { ChatInlineNotice } from '../../patterns'
import type { ToolPart } from './model'
import { notConnectedTarget } from './toolText'

export const StepNotes = ({
  parts,
  running,
}: {
  parts: readonly ToolPart[]
  live?: boolean
  recovered?: boolean
  running: boolean
}) => {
  if (running) return null
  const connects = parts
    .map((p) => notConnectedTarget(p.result))
    .filter(
      (t, i, all): t is NonNullable<typeof t> =>
        t !== null && all.findIndex((o) => o?.href === t.href) === i,
    )
  return (
    <>
      {connects.map((connect) => (
        <ChatInlineNotice
          key={connect.href}
          tone="info"
          action={{ label: `Connect ${connect.label}`, href: connect.href, external: true }}
        >
          {`${connect.label} isn't connected for you yet, so this step couldn't run.`}
        </ChatInlineNotice>
      ))}
    </>
  )
}
