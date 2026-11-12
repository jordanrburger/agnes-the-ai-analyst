import { Note } from '../../patterns'
import { fieldLabel, problemsTitle } from './problems'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

export function ProblemsNote({ builder }: { builder: SkillBuilder }) {
  const { type, problems, draft, jumpTo, dismissProblems } = builder
  if (!problems || problems.list.length === 0) return null
  const config = type ? TYPES[type] : null
  const contents = draft.plugin_source === 'library' ? 'Contents' : 'Bundle'
  return (
    <div id="skb-problems" tabIndex={-1}>
      <Note
        role="alert"
        heading={problemsTitle(problems)}
        items={problems.list.map((problem, index) => ({
          id: `${index}`,
          tone: problems.advisory ? 'neutral' : 'danger',
          title:
            problem.field && config
              ? `${fieldLabel(problem.field, config.bodyLabel, contents)} — ${problem.text}`
              : problem.text,
          action: problem.field
            ? { label: 'Take me there', onClick: () => problem.field && jumpTo(problem.field) }
            : undefined,
          onDismiss: dismissProblems,
          dismissLabel: 'Dismiss',
        }))}
      />
    </div>
  )
}
