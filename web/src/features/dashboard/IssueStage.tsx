import type { TaskStage } from './dayModel'

const R = 6
const PIE = 3.5
const CIRCUMFERENCE = 2 * Math.PI * (PIE / 2)

const FILL: Partial<Record<TaskStage, number>> = { in_progress: 0.5, in_review: 0.75 }

export function IssueStage({ stage, label }: { stage: TaskStage; label: string }) {
  const fill = FILL[stage]
  return (
    <span className="landing-day__status" data-stage={stage} role="img" aria-label={label}>
      <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
        <circle
          cx="8"
          cy="8"
          r={R}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeDasharray={stage === 'triage' ? '2 2' : undefined}
        />
        {fill !== undefined && (
          <circle
            cx="8"
            cy="8"
            r={PIE / 2}
            fill="none"
            stroke="currentColor"
            strokeWidth={PIE}
            strokeDasharray={`${CIRCUMFERENCE * fill} ${CIRCUMFERENCE}`}
            transform="rotate(-90 8 8)"
          />
        )}
        {stage === 'blocked' && (
          <path d="M5 8h6" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
        )}
      </svg>
    </span>
  )
}
