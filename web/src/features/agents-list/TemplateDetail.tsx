import { RecordTitle } from '../../patterns/RecordTitle'
import { Button } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { AppLink, FactList, OverflowMenu, ReadMore, StateView, type Fact } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { SHARING_LABEL, SHARING_PENDING } from '../../patterns/sharing'
import type { AgentsListApi } from './api'
import {
  instructionsPreview,
  readableInstructions,
  templateByline,
  templateHref,
  updateFromAgentReason,
  type AgentTemplateDetail,
  type AgentTemplateItem,
} from './templateModel'

export const COPY_NOTE = 'You get your own agent. Later changes to the template don’t change it.'

export const templateDetailKey = (id: string) => ['agent-templates', 'detail', id] as const

export function useTemplateDetail(client: Pick<AgentsListApi, 'template'>, id: string | null) {
  return useQuery({
    queryKey: templateDetailKey(id ?? ''),
    queryFn: () => client.template(id ?? ''),
    enabled: id !== null && id !== '',
    staleTime: 30_000,
    retry: false,
  })
}

export function previewFacts(t: AgentTemplateDetail): Fact[] {
  const data = t.suggested_data ?? []
  const facts: Fact[] = []
  if (t.category) facts.push({ label: 'Category', value: t.category })
  if (t.suggested_schedule)
    facts.push({ label: 'Suggested schedule', value: t.suggested_schedule.text })
  if (data.length > 0)
    facts.push({ label: 'Works best with', value: data.map((d) => d.name).join(', ') })
  if (t.tone) facts.push({ label: 'Tone', value: t.tone.charAt(0).toUpperCase() + t.tone.slice(1) })
  if (t.greeting) facts.push({ label: 'Greeting', value: `“${t.greeting}”` })
  return facts
}

export function TemplatePreview({
  template,
  compact = false,
}: {
  template: AgentTemplateDetail
  compact?: boolean
}) {
  const facts = previewFacts(template)
  return (
    <div className="agents-template__preview">
      {facts.length > 0 ? <FactList facts={facts} layout="columns" label="What it brings" /> : null}
      {template.instructions ? (
        <section className="agents-template__instructions" aria-label="Instructions">
          <h3>Instructions</h3>
          {compact ? (
            <div className="agents-template__instructions-text" data-clamped="">
              {instructionsPreview(readableInstructions(template.instructions, template.name)).head}
            </div>
          ) : (
            <ReadMore lines={5}>
              <div className="agents-template__instructions-text">
                {readableInstructions(template.instructions, template.name)}
              </div>
            </ReadMore>
          )}
        </section>
      ) : null}
      <p className="agents-template__note">
        {template.suggested_data?.length || template.suggested_schedule
          ? `${COPY_NOTE} You can keep or remove the suggested data and schedule.`
          : COPY_NOTE}
      </p>
    </div>
  )
}

function sharingFacts(t: AgentTemplateDetail, onShare?: () => void): Fact[] {
  const shared = t.shared_with ?? []
  const waiting = t.waiting_for ?? []
  const declined = t.declined_for ?? []
  const who = shared.length > 0 ? shared.join(', ') : SHARING_LABEL.private
  const facts: Fact[] = [
    {
      label: 'Who can use it',
      value: (
        <span className="agents-template__share">
          {who}
          {onShare ? (
            <Button variant="invisible" size="small" onClick={onShare}>
              Share…
            </Button>
          ) : null}
        </span>
      ),
    },
  ]
  if (waiting.length > 0) facts.push({ label: SHARING_PENDING, value: waiting.join(', ') })
  if (declined.length > 0)
    facts.push({ label: 'Declined', value: declined.join(', '), tone: 'warn' })
  return facts
}

function sourceFact(
  t: AgentTemplateDetail,
  updating: boolean,
  canChooseAgent: boolean,
  onUpdateFromAgent?: () => void,
): Fact | null {
  if (!onUpdateFromAgent) return null
  const reason = updateFromAgentReason(t)
  const choose = Boolean(reason) && canChooseAgent
  return {
    label: 'Saved from',
    value: (
      <span className="agents-template__source">
        <span>{t.source_agent_name ?? 'No agent'}</span>
        <Button
          variant="secondary"
          size="small"
          disabled={updating}
          disabledReason={reason && !choose ? reason : undefined}
          onClick={onUpdateFromAgent}
          aria-describedby={reason ? `tpl-source-${t.id}` : undefined}
        >
          {updating ? 'Updating…' : choose ? 'Choose an agent…' : 'Update from agent'}
        </Button>
        {reason ? (
          <span id={`tpl-source-${t.id}`} className="agents-template__reason">
            {reason}
          </span>
        ) : null}
        {t.review_blocked ? (
          <span className="agents-template__reason">
            The store’s review flagged this template. It stays until an admin resolves it.
          </span>
        ) : null}
        {t.pending_review ? (
          <span className="agents-template__reason">
            Your last change is being checked. People get it once that’s done.
          </span>
        ) : null}
      </span>
    ),
  }
}

export interface TemplateOwnerActions {
  onShare?: (t: AgentTemplateDetail) => void
  onEdit?: (t: AgentTemplateDetail) => void
  onUpdateFromAgent?: (t: AgentTemplateDetail) => void
  onDelete?: (t: AgentTemplateDetail) => void
  updating?: boolean
  canChooseAgent?: boolean
}

export function ownerFacts(
  t: AgentTemplateDetail,
  { onShare, onUpdateFromAgent, updating = false, canChooseAgent = false }: TemplateOwnerActions,
): Fact[] {
  if (t.section !== 'mine') return []
  return [
    ...sharingFacts(t, onShare ? () => onShare(t) : undefined),
    ...[
      sourceFact(
        t,
        updating,
        canChooseAgent,
        onUpdateFromAgent ? () => onUpdateFromAgent(t) : undefined,
      ),
    ].filter((f): f is Fact => f !== null),
  ]
}

export function ownerMenu(t: AgentTemplateDetail, { onShare, onDelete }: TemplateOwnerActions) {
  if (t.section !== 'mine') return []
  return [
    ...(onShare ? [{ label: 'Share…', onSelect: () => onShare(t) }] : []),
    ...(onDelete ? [{ label: 'Delete', danger: true, onSelect: () => onDelete(t) }] : []),
  ]
}

export function TemplateDetail({
  templateId,
  fallback,
  client,
  brand,
  fullScreen,
  onClose,
  onShare,
  onEdit,
  onUpdateFromAgent,
  onDelete,
  updating = false,
  canChooseAgent = false,
  onUse,
  using = false,
}: {
  templateId: string
  fallback?: AgentTemplateItem
  client: Pick<AgentsListApi, 'template'>
  brand: string
  fullScreen: boolean
  onClose: () => void
  onShare?: (t: AgentTemplateDetail) => void
  onEdit?: (t: AgentTemplateDetail) => void
  onUpdateFromAgent?: (t: AgentTemplateDetail) => void
  onDelete?: (t: AgentTemplateDetail) => void
  updating?: boolean
  canChooseAgent?: boolean
  onUse?: (t: AgentTemplateDetail) => void
  using?: boolean
}) {
  const query = useTemplateDetail(client, templateId)
  const t = query.data
  const name = t?.name ?? fallback?.name ?? 'Template'
  const back = fullScreen ? (
    <div className="agent-detail__back">
      <Button variant="invisible" size="small" onClick={onClose}>
        <ChevronLeftIcon aria-hidden size={18} />
        Templates
      </Button>
    </div>
  ) : null
  if (!t) {
    return (
      <article className="agent-detail agents-template" data-pane="detail" aria-label={name}>
        {back}
        {query.isError ? (
          <StateView
            state="failed"
            message="Could not load this template."
            action={
              <Button variant="secondary" onClick={() => void query.refetch()}>
                Retry
              </Button>
            }
          />
        ) : (
          <StateView state="loading" message="Loading the template…" />
        )}
      </article>
    )
  }
  const mine = t.section === 'mine'
  const menu = ownerMenu(t, { onShare, onDelete })
  const owner = ownerFacts(t, { onShare, onUpdateFromAgent, updating, canChooseAgent })
  const byline = templateByline(t, t.section, brand)
  return (
    <article className="agent-detail agents-template" data-pane="detail" aria-label={t.name}>
      {back}
      <div className="agent-detail__scroll">
        <div className="agent-detail__col">
          <header className="agents-template__head">
            <AgentAvatar seed={t.id} size={44} flat look={t.avatar} />
            <div className="agents-template__title">
              <RecordTitle className="agents-template__name">{t.name}</RecordTitle>
              {byline ? <p>{byline}</p> : null}
            </div>
            <div className="agents-template__actions">
              {mine && onEdit ? (
                <Button variant="secondary" onClick={() => onEdit(t)}>
                  Edit template
                </Button>
              ) : null}
              {onUse ? (
                <Button
                  onClick={() => onUse(t)}
                  disabledReason={using ? 'Creating the agent…' : undefined}
                >
                  Use template
                </Button>
              ) : (
                <Button asChild>
                  <AppLink href={templateHref(t)}>Use template</AppLink>
                </Button>
              )}
              {menu.length > 0 ? (
                <OverflowMenu label={`More actions for ${t.name}`} items={menu} />
              ) : null}
            </div>
          </header>
          {t.description ? <p className="agents-template__lead">{t.description}</p> : null}
          {owner.length > 0 ? (
            <div className="agents-template__owner">
              <FactList facts={owner} layout="columns" label="Sharing" />
            </div>
          ) : null}
          <TemplatePreview template={t} />
        </div>
      </div>
    </article>
  )
}
