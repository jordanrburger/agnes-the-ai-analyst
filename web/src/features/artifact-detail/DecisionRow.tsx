import { Badge, Button, ButtonInline, Collapsible } from '@keboola/design'
import { AppLink } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import type { Decision } from './api'
import { OUTCOME_COLOR, decisionMeta } from './decisions'

export interface DecisionRowProps {
  decision: Decision
  byId: Map<string, Decision>
  open: boolean
  flash?: boolean
  canWrite: boolean
  loading: boolean
  onOpenChange: (open: boolean) => void
  onJump: (id: string) => void
  onEdit: () => void
  onDelete: () => void
}

export const decisionAnchor = (id: string) => `decision-${id}`

export function DecisionRow({
  decision: d,
  byId,
  open,
  flash = false,
  canWrite,
  loading,
  onOpenChange,
  onJump,
  onEdit,
  onDelete,
}: DecisionRowProps) {
  const replaced = d.superseded_by_id ? byId.get(d.superseded_by_id) : undefined
  const replaces = d.supersedes_id ? byId.get(d.supersedes_id) : undefined
  return (
    <Collapsible open={open} onOpenChange={onOpenChange}>
      <div
        id={decisionAnchor(d.id)}
        data-flash={flash ? '' : undefined}
        className={`tw:flex tw:flex-col tw:gap-2 tw:border-b tw:py-2${flash ? ' tw:border-primary' : ''}`}
      >
        <Collapsible.Trigger asChild>
          <Button variant="invisible" className="tw:justify-start" aria-expanded={open}>
            <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <span
                className={`tw:font-semibold${d.superseded ? ' tw:text-muted-foreground tw:line-through' : ''}`}
              >
                {d.title}
              </span>
              <Badge variant="pill" color={OUTCOME_COLOR[d.outcome]}>
                {d.outcome}
              </Badge>
              {d.superseded && (
                <Badge variant="pill" color="gray-inverse">
                  superseded
                </Badge>
              )}
              {d.version_number && (
                <Badge variant="pill" color="blue-inverse">
                  v{d.version_number}
                </Badge>
              )}
              <span className="tw:text-sm tw:text-muted-foreground">{decisionMeta(d)}</span>
            </span>
          </Button>
        </Collapsible.Trigger>
        <Collapsible.Content>
          <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
            {d.statement && <ProseBlock source={d.statement} />}
            {d.rationale && (
              <>
                <p className="tw:m-0 tw:font-semibold">Rationale</p>
                <ProseBlock source={d.rationale} />
              </>
            )}
            {d.superseded_by_id && (
              <p className="tw:m-0">
                Superseded by{' '}
                {replaced ? (
                  <ButtonInline onClick={() => onJump(replaced.id)}>{replaced.title}</ButtonInline>
                ) : (
                  'a newer decision'
                )}
                .
              </p>
            )}
            {d.supersedes_id && (
              <p className="tw:m-0">
                Replaces{' '}
                {replaces ? (
                  <ButtonInline onClick={() => onJump(replaces.id)}>{replaces.title}</ButtonInline>
                ) : (
                  'an earlier decision'
                )}
                .
              </p>
            )}
            {d.source_threads.length > 0 && (
              <>
                <p className="tw:m-0 tw:font-semibold">Comments it came from</p>
                <ul className="tw:m-0 tw:pl-4">
                  {d.source_threads.map((source, index) => (
                    <li key={source.id ?? index}>
                      {!source.available ? (
                        'Source comment unavailable'
                      ) : source.url ? (
                        <AppLink href={source.url}>{source.label ?? 'Comment'}</AppLink>
                      ) : (
                        (source.label ?? 'Comment')
                      )}
                      {source.available && source.version_number
                        ? ` · on v${source.version_number}`
                        : ''}
                    </li>
                  ))}
                </ul>
              </>
            )}
            {d.recorded_by_name && (
              <p className="tw:m-0 tw:text-muted-foreground">Recorded by {d.recorded_by_name}.</p>
            )}
            {canWrite && (
              <div className="tw:flex tw:gap-2">
                <Button variant="secondary" size="small" disabled={loading} onClick={onEdit}>
                  Edit
                </Button>
                <Button variant="danger" size="small" onClick={onDelete}>
                  Delete
                </Button>
              </div>
            )}
          </div>
        </Collapsible.Content>
      </div>
    </Collapsible>
  )
}
