import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import {
  FactList,
  KindTile,
  StateView,
  type DetailHeader,
  type DetailSection,
} from '../../patterns'
import {
  DefinitionBody,
  askAboutDefinition,
  definitionFacts,
  definitionMark,
  definitionReportTarget,
  definitionSubtitle,
  type DefinitionContext,
} from './DefinitionBody'
import { definitionKeyOfPath, findDefinition, kindInfo, type DefinitionRow } from './definitions'
import { knowledgeStatus } from './KnowledgeStatus'
import { pageActions, type ReportOpener } from './panelParts'
import { knowledgePath } from './tabs'
import { useKnowledgeDefinitions } from './useDefinitions'

export function useDefinitionPage(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
  splat: string,
) {
  const { definitions, models, rows, usedFor, usagePending } = useKnowledgeDefinitions(
    api,
    bootstrap,
    true,
  )
  const key = definitionKeyOfPath(splat)
  const row = findDefinition(rows, key)
  const loaded = definitions.isSuccess && !models.isPending
  const missing = loaded && row === undefined
  const query = {
    data: row,
    isPending: !loaded && !definitions.isError,
    isError: definitions.isError || missing,
    error: missing ? new ApiError('not found', 404) : (definitions.error ?? undefined),
  }
  const ctx = (r: DefinitionRow, report?: ReportOpener): DefinitionContext => ({
    api,
    rows,
    usedIn: usedFor(r),
    usagePending,
    hrefFor: (k) => rows.find((x) => x.key === k)?.href ?? '',
    report,
    viewerId: bootstrap.user.id,
  })
  return { query, ctx }
}

export function definitionHeader(
  row: DefinitionRow,
  isAdmin: boolean,
  report?: ReportOpener,
): DetailHeader {
  const tile = kindInfo(row.kind)
  return {
    title: row.name,
    mark: <KindTile kind={tile.glyph} tone={tile.tone} size={40} />,
    subtitle: definitionSubtitle(row),
    status: definitionMark(row) ? knowledgeStatus(definitionMark(row)!) : undefined,
    back: { href: knowledgePath('definitions'), label: 'Definitions' },
    ...pageActions({
      menu: isAdmin ? [{ label: 'Manage this definition', href: row.manageHref }] : undefined,
      onAsk: () => askAboutDefinition(row),
      report,
      target: definitionReportTarget(row),
      link: window.location.href,
    }),
  }
}

export function definitionSections(row: DefinitionRow, ctx: DefinitionContext): DetailSection[] {
  return [
    {
      id: 'definition',
      title: 'Definition',
      frame: false,
      body: <DefinitionBody row={row} ctx={ctx} omitFacts />,
    },
  ]
}

export function definitionAsideSections(
  row: DefinitionRow,
  viewerId: string | null = null,
): DetailSection[] {
  const facts = definitionFacts(row, viewerId)
  return facts.length === 0
    ? []
    : [{ id: 'details', title: 'Details', body: <FactList facts={facts} layout="properties" /> }]
}

export const DEFINITION_FAILED = (
  <StateView state="failed" message="This definition couldn’t be loaded." />
)

export const DEFINITION_NOT_FOUND = (
  <StateView
    state="not_found"
    message="This definition doesn’t exist or you don’t have access to it."
  />
)
