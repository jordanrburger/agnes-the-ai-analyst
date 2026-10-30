import { ButtonInline, Skeleton } from '@keboola/design'
import { LinkIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { AppLink, ListRow, clock, daysFrom, relativeAgo, shortDate, toDate } from '../../patterns'
import { FactList, type Fact } from '../../patterns/FactList'
import { ProseBlock } from '../../patterns/ProseView'
import { ReadMore } from '../../patterns/ReadMore'
import { SidePanelSection } from '../../patterns/SidePanel'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { IssueDetail, homeDashboardApi } from './api'
import type { DayItem } from './dayModel'
import { IssueStage } from './IssueStage'
import { PRIORITY_WORD, STAGE_WORD, stageWord, type Task } from './tasks'

type Client = ReturnType<typeof homeDashboardApi>

const PRIORITY_ALL: Record<number, string> = { ...PRIORITY_WORD, 3: 'Medium', 4: 'Low' }

const GITHUB_PULL = /^https:\/\/github\.com\/[^/]+\/([^/]+)\/pull\/(\d+)/

const HOST_LOGO: Record<string, { slug: string; name: string }> = {
  'github.com': { slug: 'github', name: 'GitHub' },
  'gitlab.com': { slug: 'gitlab', name: 'GitLab' },
  'docs.google.com': { slug: 'google-docs', name: 'Google Docs' },
  'drive.google.com': { slug: 'google-drive', name: 'Google Drive' },
  'www.notion.so': { slug: 'notion', name: 'Notion' },
  'notion.so': { slug: 'notion', name: 'Notion' },
  'sentry.io': { slug: 'sentry', name: 'Sentry' },
  'app.slack.com': { slug: 'slack', name: 'Slack' },
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return ''
  }
}

export const issueKey = (task: Task) => task.key ?? task.id.slice(task.id.indexOf(':') + 1)

function inStatusFor(since: string | null | undefined, now: Date): string | null {
  const at = toDate(since)
  if (!at) return null
  const days = -daysFrom(at, now)
  if (days <= 0) return 'since today'
  if (days === 1) return 'since yesterday'
  return `for ${days} days, since ${shortDate(at, now)}`
}

function statusFact(task: Task, detail: IssueDetail | undefined, now: Date): Fact {
  const word = task.stage === 'blocked' ? STAGE_WORD.blocked : stageWord(task)
  const since = inStatusFor(detail?.status_since, now)
  return {
    label: 'Status',
    value: (
      <span className="tw:inline-flex tw:items-center tw:gap-1.5">
        <IssueStage stage={task.stage} label={STAGE_WORD[task.stage]} />
        <span>
          {word}
          {since && <span className="tw:text-muted-foreground"> {since}</span>}
        </span>
      </span>
    ),
  }
}

function issueLink(key: string, url: string | null | undefined, title?: string | null) {
  const text = title ? `${key} ${title}` : key
  return url ? (
    <AppLink href={url} target="_blank" rel="noopener noreferrer" className="landing-card__link">
      {text}
    </AppLink>
  ) : (
    text
  )
}

function facts(task: Task, detail: IssueDetail | undefined, now: Date): Fact[] {
  const due = toDate(task.due)
  const about = task.about
  return [
    statusFact(task, detail, now),
    { label: 'Priority', value: task.priority ? PRIORITY_ALL[task.priority] : null },
    { label: 'Due', value: due ? shortDate(due, now) : null },
    {
      label: 'Part of',
      value: detail?.parent
        ? issueLink(detail.parent.key, detail.parent.url, detail.parent.title)
        : null,
    },
    { label: 'Labels', value: about?.labels?.join(', ') },
  ].filter((fact) => fact.value)
}

function pullLabel(url: string): string | null {
  const match = GITHUB_PULL.exec(url)
  return match ? `${match[1]} #${match[2]}` : null
}

function Links({ links }: { links: IssueDetail['links'] }) {
  return (
    <div className="landing-list" role="list" aria-label="Linked work">
      {links.map((link) => {
        const pull = pullLabel(link.url)
        const host = hostOf(link.url)
        const logo = HOST_LOGO[host]
        return (
          <ListRow
            key={link.url}
            href={link.url}
            newTab
            mark={
              logo ? (
                <McpIcon slug={logo.slug} name={logo.name} hasIcon size={20} />
              ) : (
                <span className="landing-day__link-mark" aria-hidden>
                  <LinkIcon size={14} />
                </span>
              )
            }
            title={link.title}
            sub={pull ? `Pull request · ${pull}` : host.replace(/^www\./, '')}
            clamp={1}
          />
        )
      })}
    </div>
  )
}

function Comments({ detail, url, now }: { detail: IssueDetail; url?: string; now: Date }) {
  const more = (detail.comment_count ?? 0) - detail.comments.length
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {detail.comments.map((comment, i) => (
        <article key={`${comment.created_at}-${i}`} className="tw:flex tw:flex-col tw:gap-1">
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            <span className="tw:font-medium tw:text-foreground">{comment.author ?? 'Someone'}</span>
            {comment.created_at && ` · ${relativeAgo(comment.created_at, now)}`}
          </p>
          <ReadMore lines={4}>
            <div className="tw:text-sm">
              <ProseBlock source={comment.body} />
            </div>
          </ReadMore>
        </article>
      ))}
      {more > 0 &&
        (url ? (
          <AppLink
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="landing-card__more"
          >
            {more} more in Linear
          </AppLink>
        ) : (
          <p className="landing-card__more tw:m-0">{more} more in Linear</p>
        ))}
    </div>
  )
}

function Loading() {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2" aria-busy="true" aria-label="Loading from Linear">
      <Skeleton className="tw:h-4 tw:w-3/5" />
      <Skeleton className="tw:h-4 tw:w-full" />
      <Skeleton className="tw:h-4 tw:w-4/5" />
    </div>
  )
}

export function IssueSections({
  client,
  item,
  now,
  brief,
}: {
  client: Client
  item: Extract<DayItem, { kind: 'task' }>
  now: Date
  brief: ReactNode
}) {
  const key = issueKey(item)
  const query = useQuery({
    queryKey: ['home-dashboard', 'issue', key],
    queryFn: () => client.issue(key),
    staleTime: 60_000,
    retry: false,
  })
  const detail = query.data?.state === 'ready' ? query.data : undefined
  const failed = query.isError || (query.data && query.data.state !== 'ready')
  const description = detail?.description ?? item.about?.description
  const mentions = (item.mentions ?? [])
    .map((m) => toDate(m.start))
    .filter((at): at is Date => !!at && at.getTime() > now.getTime() - 60 * 60_000)
  return (
    <>
      <FactList facts={facts(item, detail, now)} layout="columns" />
      {detail && detail.blocked_by.length > 0 && (
        <SidePanelSection title="Blocked by">
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0 tw:text-sm">
            {detail.blocked_by.map((ref) => (
              <li key={ref.key}>
                {issueLink(ref.key, ref.url, ref.title)}
                {ref.status && <span className="tw:text-muted-foreground"> · {ref.status}</span>}
              </li>
            ))}
          </ul>
        </SidePanelSection>
      )}
      {mentions.length > 0 && (
        <SidePanelSection title="Today">
          <p className="tw:m-0 tw:text-sm">
            On the agenda of your {mentions.map((at) => clock(at)).join(' and ')} meeting
            {mentions.length > 1 ? 's' : ''}.
          </p>
        </SidePanelSection>
      )}
      {brief}
      {query.isPending && (
        <SidePanelSection title="From Linear">
          <Loading />
        </SidePanelSection>
      )}
      {failed && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Comments and linked work couldn’t be read from Linear.{' '}
          <ButtonInline onClick={() => void query.refetch()}>Try again</ButtonInline>
        </p>
      )}
      {detail && detail.links.length > 0 && (
        <SidePanelSection title={`Linked work · ${detail.links.length}`}>
          <Links links={detail.links} />
        </SidePanelSection>
      )}
      {detail && detail.comments.length > 0 && (
        <SidePanelSection title={`Latest comments · ${detail.comment_count}`}>
          <Comments detail={detail} url={item.about?.url} now={now} />
        </SidePanelSection>
      )}
      {description && (
        <SidePanelSection title="Description">
          <ReadMore lines={8}>
            <div className="tw:text-sm">
              <ProseBlock source={description} />
            </div>
          </ReadMore>
        </SidePanelSection>
      )}
    </>
  )
}
