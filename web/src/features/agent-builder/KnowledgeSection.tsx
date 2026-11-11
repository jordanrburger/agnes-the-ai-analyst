import { Button } from '@keboola/design'
import { Plus } from '@keboola/design/icons'
import { Note, StateView } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { IconButton } from '../../patterns/IconButton'
import {
  KIND_LABEL,
  dataGapText,
  knowledgeCount,
  toggled,
  unknownKnowledge,
  type DataGap,
} from './ingredients'
import { IngredientRow, RemoveButton, RowText } from './IngredientRow'
import type { BuilderAgent, KnowledgeSource } from './model'
import { useSectionLink } from './sectionLink'
import { pluralize } from '../../patterns/pluralize'

export const KIND_COLOR = {
  data: 'cyan-inverse',
  memory: 'purple-inverse',
  file: 'amber-inverse',
} as const

const TITLE = 'Data & resources'
const ADD = 'Add data, memory or files'

export interface KnowledgeSectionProps {
  number: number
  agent: BuilderAgent
  readOnly: boolean
  owned: boolean
  pool: KnowledgeSource[]
  attachedNames: Record<string, string>
  artifactReach: boolean
  dataGaps: DataGap[]
  onChange: (knowledge: string[]) => void
  onAdd: () => void
}

export function KnowledgeSection({
  number,
  agent,
  readOnly,
  owned,
  pool,
  attachedNames,
  artifactReach,
  dataGaps,
  onChange,
  onAdd,
}: KnowledgeSectionProps) {
  const link = useSectionLink('knowledge')
  const attached = pool.filter((source) => agent.knowledge.includes(source.id))
  const unknown = agent.knowledge.filter((id) => !pool.some((source) => source.id === id))
  const total = knowledgeCount(agent.knowledge, { owned, pool, attachedNames })
  const remove = (id: string) => onChange(toggled(agent.knowledge, id))
  const gap = dataGapText(dataGaps)
  const addButton = !readOnly && (
    <Button variant="secondary" onClick={onAdd}>
      + {ADD}
    </Button>
  )
  return (
    <BuilderSection
      {...link}
      number={number}
      title={TITLE}
      note="what it knows"
      summary={pluralize(total, 'source')}
      actions={
        !readOnly && (
          <IconButton variant="invisible" size="small" label={`Add to ${TITLE}`} onClick={onAdd}>
            <Plus aria-hidden />
          </IconButton>
        )
      }
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        What this agent is allowed to reach. Outside of this it says it cannot help, rather than
        guessing.
      </p>
      {gap && <Note tone="neutral">{gap}</Note>}
      {artifactReach && (
        <Note tone="neutral">
          This agent can read every artifact you can open, and comment where comments are open.
        </Note>
      )}
      {attached.length === 0 && unknown.length === 0 ? (
        <StateView
          state="empty"
          message={
            <>
              <strong>Nothing grounded yet.</strong> Say what it should know — “ground it in our
              sales data” — and the builder attaches it. Or add one by hand.
            </>
          }
          action={addButton || undefined}
        />
      ) : (
        <>
          {attached.map((source) => (
            <IngredientRow
              key={source.id}
              name={source.name}
              kind={{ label: KIND_LABEL[source.kind], color: KIND_COLOR[source.kind] }}
              meta={source.meta ? [source.meta] : undefined}
              action={
                !readOnly && <RemoveButton label={source.name} onClick={() => remove(source.id)} />
              }
            >
              {source.description && <RowText>{source.description}</RowText>}
            </IngredientRow>
          ))}
          {unknown.map((id) => {
            const row = unknownKnowledge(id, { owned, attachedNames })
            return (
              <IngredientRow
                key={id}
                name={row.name}
                state={row.state}
                action={!readOnly && <RemoveButton label={row.name} onClick={() => remove(id)} />}
              >
                {row.description && <RowText>{row.description}</RowText>}
              </IngredientRow>
            )
          })}
          {addButton}
        </>
      )}
    </BuilderSection>
  )
}
