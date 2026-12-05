import { Button } from '@keboola/design'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { FlowLane } from '../../patterns/flowLayout'
import { ActivityList, FactList, StateView, type ActivityItem } from '../../patterns'
import type { RowAction } from '../../patterns/RowActions'
import { SectionCard } from '../../patterns/SectionCard'
import { ApprovalConfirm } from './ApprovalDecision'
import { RUN_KEY } from './keys'
import { momentWhen } from './RunStrip'
import { PartyMark } from './PartyMark'
import { heldBy } from './questionHolder'
import {
  openPass,
  resultLine,
  tookText,
  waitsForViewer,
  youFirst,
  type Pass,
  type PassSide,
} from './passes'
import type { StepTitles } from './present'
import { StepWaits, useViewerWaits, waitHeading, waitRef } from './StepWaits'
import type { RunStep } from './types'
import { useAnswerTask } from './useAnswerTask'
import { useApprovalDecision } from './useApprovalDecision'
import { useNow } from './useNow'

export const PASSED_TITLE = 'Handoffs'
export const PASSED_META = 'Who passed what to whom, newest first'
export const PASSED_EMPTY_OPEN = 'Nothing has changed hands in this run yet.'
export const PASSED_EMPTY_DONE = 'Nothing changed hands in this run.'
export const PASSED_COLUMNS = ['From', 'To', 'What changed hands', 'State', 'At'] as const

function sideLine(side: PassSide): string {
  if (!side.step) return side.who
  const took = tookText(side.step)
  return [`${side.title}: ${resultLine(side.step)}`, took ? `took ${took}` : null]
    .filter(Boolean)
    .join(' · ')
}

export function PassedBetweenSteps({
  api,
  workflowId,
  runId,
  rootId,
  rows,
  steps,
  titles,
  picked,
  onPick,
  onShow,
  laneOf,
  finished = false,
}: {
  api: ApiClient
  workflowId: string
  runId: string
  rootId: string | undefined
  rows: readonly Pass[]
  steps: readonly RunStep[]
  titles: StepTitles
  picked: string | null | undefined
  onPick: (id: string | null) => void
  onShow: (nodeId: string) => void
  laneOf?: (nodeId: string) => FlowLane | undefined
  finished?: boolean
}) {
  const party = (side: PassSide) => {
    const lane = heldBy(laneOf?.(side.nodeId), side.step)
    return lane ? { name: lane.label, mark: <PartyMark lane={lane} /> } : { name: side.who }
  }
  const now = useNow()
  const viewerWait = useViewerWaits(api, workflowId, rootId, steps)
  const answers = useAnswerTask(api, [RUN_KEY(workflowId, runId)])
  const [decided, setDecided] = useState<ReadonlySet<string>>(() => new Set())
  const decision = useApprovalDecision(api, [RUN_KEY(workflowId, runId)], (choice) =>
    setDecided((current) => new Set(current).add(choice.approval.id)),
  )
  const open = openPass(rows, picked)
  const sameHands = (row: Pass) => {
    if (row.from.step || waitsForViewer(row)) return false
    const from = laneOf?.(row.from.nodeId)
    return from !== undefined && from.id === laneOf?.(row.to.nodeId)?.id
  }
  const ordered = youFirst(rows.filter((row) => !sameHands(row)))

  const items: ActivityItem[] = ordered.map((row) => {
    const step = row.to.step
    const wait = step?.waits_for ?? null
    const found = step ? viewerWait(step) : { loading: false }
    const waitId = step ? waitRef(step) : null
    const mine = waitsForViewer(row)
    const actions: RowAction[] = []
    if (
      mine &&
      wait?.kind === 'approval' &&
      found.approval &&
      !found.approval.approver_unavailable
    ) {
      const approval = found.approval
      actions.push({
        label: 'Reject',
        onClick: () => decision.choose({ approval, decision: 'reject' }),
      })
      if (approval.content) {
        actions.push({
          label: 'Approve',
          tone: 'primary',
          onClick: () => decision.choose({ approval, decision: 'approve' }),
        })
      }
    }
    if (mine && wait?.kind === 'question') {
      actions.push(
        found.task || !waitId
          ? { label: 'Answer', tone: 'primary', onClick: () => onShow(row.to.nodeId) }
          : {
              label: 'Answer',
              tone: 'primary',
              href: `/workflow-tasks/${encodeURIComponent(waitId)}`,
            },
      )
    }
    const isOpen = open === row.id
    return {
      id: row.id,
      tone: row.state.tone,
      title: row.what,
      context: [`${row.from.title} → ${row.to.title}`, wait && !mine ? waitHeading(wait) : null]
        .filter(Boolean)
        .join(' · '),
      parties: { from: party(row.from), to: party(row.to) },
      outcome: row.state.label || undefined,
      outcomeTone: row.state.tone,
      outcomeGlyph: row.state.tone === 'waiting',
      when: row.at ? momentWhen(row.at, now) : '',
      current: isOpen,
      open: isOpen,
      onToggle: () => onPick(isOpen ? null : row.id),
      actions,
      menuLabel: `More for ${row.from.title} → ${row.to.title}`,
      panel: (
        <div className="tw:flex tw:flex-col tw:gap-3 tw:py-3">
          <FactList
            layout="properties"
            label="The two steps"
            facts={[
              { label: 'From', value: sideLine(row.from) },
              { label: 'To', value: sideLine(row.to) },
            ]}
          />
          {wait && step && mine && wait.kind === 'question' && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              The question is in this step's card in the diagram. Answer it there.
            </p>
          )}
          {wait && step && !(mine && wait.kind === 'question') && (
            <StepWaits
              wait={wait}
              waitId={waitId}
              found={found}
              sent={waitId !== null && (answers.problems[waitId] === '' || decided.has(waitId))}
              answering={waitId !== null && answers.busyTaskId === waitId}
              problem={(waitId && answers.problems[waitId]) || undefined}
              titles={titles}
              showButtons={false}
              onAnswer={answers.answer}
              onDecide={decision.choose}
            />
          )}
          <div>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => onShow(row.to.nodeId)}
            >
              Show in diagram
            </Button>
          </div>
        </div>
      ),
    }
  })

  return (
    <SectionCard id="workflow-passed" title={PASSED_TITLE} meta={PASSED_META}>
      {items.length === 0 ? (
        <StateView state="empty" message={finished ? PASSED_EMPTY_DONE : PASSED_EMPTY_OPEN} />
      ) : (
        <ActivityList label={PASSED_TITLE} layout="table" columns={PASSED_COLUMNS} items={items} />
      )}
      <ApprovalConfirm decision={decision} open />
    </SectionCard>
  )
}
