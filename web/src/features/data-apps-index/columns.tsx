import { AppLink } from '../../patterns/AppLink'
import type { ReactNode } from 'react'
import { Badge } from '@keboola/design'
import { Link2, Server } from '@keboola/design/icons'
import { fromMarkdown } from 'mdast-util-from-markdown'
import { gfmFromMarkdown } from 'mdast-util-gfm'
import { gfm } from 'micromark-extension-gfm'
import {
  IndexCardLink,
  OverflowMenu,
  Timestamp,
  type Column,
  type OverflowMenuItem,
} from '../../patterns'
import { appState } from '../data-app-detail/present'
import { AppArt } from './appArt'
import { opensOf, ownerOf, type DataAppRow } from './types'
import { StatusMark } from '../../patterns/StatusMark'
import { pluralize } from '../../patterns/pluralize'

function kindBadge(row: DataAppRow) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:gap-1">
      {row.kind === 'linked' ? (
        <Badge color="gray-inverse">Linked</Badge>
      ) : (
        <Badge color="blue-inverse">Hosted</Badge>
      )}
      {row.service_account && <Badge color="teal-inverse">Service app</Badge>}
    </span>
  )
}

function runsAs(row: DataAppRow): string | null {
  if (!row.service_account) return null
  return `Runs as ${row.service_account.name ?? 'a service account'}`
}

export function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Muted>—</Muted>
  return <StatusMark {...appState(row)} />
}

function Muted({ children }: { children: string }) {
  return <span className="tw:text-muted-foreground">{children}</span>
}

function lastDeployedCell(row: DataAppRow) {
  if (row.kind === 'linked' || !row.last_deploy_at) return <Muted>—</Muted>
  return <>{row.last_deploy_at.replace('T', ' ').slice(0, 16)}</>
}

export const dataAppColumns: Column<DataAppRow>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (r) => (
      <>
        <AppLink href={`/apps/detail/${r.slug}`}>{r.name}</AppLink>
        {r.visible_as_admin && <Muted> · Visible as admin</Muted>}
      </>
    ),
  },
  { id: 'slug', header: 'Slug', cell: (r) => <code>{r.slug}</code> },
  { id: 'kind', header: 'Kind', cell: kindBadge },
  { id: 'state', header: 'State', cell: stateBadge },
  {
    id: 'owner',
    header: 'Owner',
    cell: (r) => ownerOf(r) ?? <Muted>—</Muted>,
  },
  {
    id: 'last_deployed',
    header: 'Last deployed',
    cell: lastDeployedCell,
  },
  {
    id: 'open',
    header: 'Open',
    cell: (r) =>
      r.reachable ? (
        <AppLink href={r.url} external>
          Open
        </AppLink>
      ) : (
        <Muted>not running</Muted>
      ),
  },
]

interface MarkdownNode {
  type: string
  value?: unknown
  alt?: string | null
  children?: MarkdownNode[]
}

const BLOCK_PARENTS = new Set(['root', 'blockquote', 'list', 'listItem', 'table', 'tableRow'])

function markdownText(node: MarkdownNode): string {
  if (typeof node.value === 'string') return node.value
  if (node.type === 'image' || node.type === 'imageReference') return node.alt ?? ''
  if (node.type === 'break') return ' '
  if (node.type === 'footnoteDefinition') return ''
  const parts = (node.children ?? []).map(markdownText)
  return parts.join(BLOCK_PARENTS.has(node.type) ? ' ' : '')
}

export function plainDescription(source: string | null | undefined): string {
  const tree = fromMarkdown(source ?? '', {
    extensions: [gfm()],
    mdastExtensions: [gfmFromMarkdown()],
  })
  return markdownText(tree).replace(/\s+/g, ' ').trim()
}

export function stateLabel(row: DataAppRow): string {
  return row.kind === 'linked' ? 'Linked' : appState(row).label
}

export function dataAppCard(
  row: DataAppRow,
  menu: OverflowMenuItem[] = [],
  onActivate?: () => void,
) {
  const deployed = row.kind === 'linked' ? null : row.last_deploy_at
  const opens = opensOf(row)
  const owner = ownerOf(row)
  const account = runsAs(row)
  const meta: ReactNode[] = [
    ...(account ? [account] : []),
    ...(owner ? [owner] : []),
    ...(row.visible_as_admin ? ['Visible as admin'] : []),
    ...(deployed ? [<Timestamp key="deployed" value={deployed} />] : []),
    ...(opens ? [pluralize(opens.total, 'open')] : []),
  ]
  return (
    <IndexCardLink
      href={`/apps/detail/${row.slug}`}
      onActivate={onActivate}
      media={
        <div className="tw:relative tw:w-full tw:h-full">
          {row.cover_url ? (
            <img
              src={row.cover_url}
              alt=""
              loading="lazy"
              className="tw:w-full tw:h-full tw:object-cover"
            />
          ) : (
            <AppArt name={row.name} slug={row.slug} description={row.effective_description} />
          )}
          <span className="tw:absolute tw:left-2 tw:bottom-2 tw:inline-flex tw:gap-1">
            <Badge color={row.kind === 'linked' ? 'gray-inverse' : 'blue-inverse'}>
              <span className="tw:inline-flex tw:items-center tw:gap-1">
                {row.kind === 'linked' ? (
                  <Link2 aria-hidden size={12} />
                ) : (
                  <Server aria-hidden size={12} />
                )}
                {row.kind === 'linked' ? 'Linked' : 'Hosted'}
              </span>
            </Badge>
            {row.service_account && <Badge color="teal-inverse">Service app</Badge>}
          </span>
        </div>
      }
      actions={
        menu.length > 0 ? (
          <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
        ) : undefined
      }
      title={row.name}
      description={plainDescription(row.effective_description) || undefined}
      detail={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
          {row.kind === 'hosted' && <StatusMark {...appState(row)} />}
          {meta.map((part, index) => (
            <span key={index}>
              {index > 0 || row.kind === 'hosted' ? '· ' : ''}
              {part}
            </span>
          ))}
        </span>
      }
    />
  )
}
