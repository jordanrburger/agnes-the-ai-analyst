import {
  CodeBlock,
  FactList,
  Note,
  RowActions,
  Timestamp,
  type DetailSection,
  type Fact,
  type RowAction,
} from '../../patterns'
import { sourceLabel } from '../mcp-sources/displayName'
import type { MCPSourceDetail, MCPSourceInstructions } from './types'
import { currentBrand } from '../../brand'

export interface InstructionsContext {
  busy: boolean
  onApprove: (receivedSha: string) => void
  onRevoke: () => void
}

const description = (brand: string) =>
  `What this source’s server tells the model when ${brand} connects to it, such as which tool to call first. The model receives it only after you approve this exact text, labelled as coming from this source, and only for people who can use the source’s tools.`

export function instructionsState(view: MCPSourceInstructions): string {
  if (!view.available) return 'Unavailable'
  if (!view.received) return 'Not received yet'
  if (view.approved_is_current) return 'Delivered to the model'
  if (view.approved) return 'Changed since approval'
  if (!view.received_text) return 'None sent'
  return 'Not delivered'
}

function facts(view: MCPSourceInstructions): Fact[] {
  const size = `${view.received_chars} characters`
  const list: Fact[] = [
    { label: 'Received', value: <Timestamp value={view.received_at ?? null} /> },
    {
      label: 'Size',
      value: view.truncated ? `${size}; the first ${view.limit_chars} are kept` : size,
      tone: view.truncated ? 'warn' : undefined,
    },
  ]
  if (view.approved) {
    list.push({
      label: 'Approved',
      value: (
        <>
          <Timestamp value={view.approved_at ?? null} />
          {view.approved_by ? ` by ${view.approved_by}` : ''}
        </>
      ),
    })
  }
  return list
}

function actions(view: MCPSourceInstructions, ctx: InstructionsContext): RowAction[] {
  const list: RowAction[] = []
  const sha = view.received_sha
  if (view.received_text && sha && !view.approved_is_current) {
    list.push({
      label: ctx.busy ? 'Saving…' : 'Approve',
      tone: 'primary',
      disabled: ctx.busy,
      onClick: () => ctx.onApprove(sha),
    })
  }
  if (view.approved) {
    list.push({ label: 'Stop delivering', disabled: ctx.busy, onClick: ctx.onRevoke })
  }
  return list
}

function body(source: MCPSourceDetail, view: MCPSourceInstructions) {
  if (!view.available) {
    return <p className="tw:text-sm tw:text-muted-foreground">Needs a Postgres-backed instance.</p>
  }
  if (!view.received) {
    return (
      <p className="tw:text-sm tw:text-muted-foreground">
        Nothing received yet. Test connection reads what the source sends.
      </p>
    )
  }
  const changed = view.approved && !view.approved_is_current
  return (
    <>
      <p className="tw:text-sm tw:text-muted-foreground">{description(currentBrand().full)}</p>
      {changed && (
        <Note tone="warn" heading="The source now sends different instructions">
          The text you approved earlier is still delivered. The changes are marked below; approve
          the new text or stop delivering.
        </Note>
      )}
      {view.received_text ? (
        <CodeBlock
          code={view.received_text}
          compareTo={changed ? (view.approved_text ?? '') : undefined}
          label={`Instructions from ${sourceLabel(source)}`}
          wrap
        />
      ) : (
        <p className="tw:text-sm tw:text-muted-foreground">The source sends no instructions.</p>
      )}
      <FactList facts={facts(view)} />
    </>
  )
}

export function instructionsSection(
  source: MCPSourceDetail,
  view: MCPSourceInstructions,
  ctx: InstructionsContext,
): DetailSection {
  return {
    id: 'source-instructions',
    title: 'Instructions',
    meta: instructionsState(view),
    actions: <RowActions actions={actions(view, ctx)} />,
    body: body(source, view),
  }
}
