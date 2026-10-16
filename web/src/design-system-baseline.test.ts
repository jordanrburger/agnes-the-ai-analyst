import { ESLint } from 'eslint'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import baseline from '../design-system-baseline.json'
import { routeRecords } from '../gates/lib/pageRegistry'

const manifest = { routes: routeRecords() }

const WEB = join(__dirname, '..')
type TagCounts = Record<string, number>
const NATIVE_ELEMENT_CEILING: Record<string, TagCounts> = {
  'src/features/admin-adoption/sections.tsx': { a: 1 },
  'src/features/admin-agents/AgentPanel.tsx': { a: 1 },
  'src/features/admin-agents/columns.tsx': { a: 4 },
  'src/features/admin-agents/PendingBlock.tsx': { a: 1 },
  'src/features/admin-news/DraftPanel.tsx': { details: 1, hr: 1 },
  'src/features/admin-prompts/repository.tsx': { a: 1 },
  'src/features/admin-server-config/BrandPreview.tsx': { details: 1 },
  'src/features/admin-server-config/connections/dataSources.tsx': { a: 2 },
  'src/features/admin-server-config/connections/operations.tsx': { label: 1 },
  'src/features/admin-server-config/connections/signOn.tsx': { a: 1 },
  'src/features/admin-session-detail/sections.tsx': { a: 2 },
  'src/features/admin-sessions/columns.tsx': { a: 1 },
  'src/features/admin-user-detail/sections.tsx': { a: 7 },
  'src/features/admin-users/columns.tsx': { a: 2 },
  'src/features/admin-users/dialogs.tsx': { a: 1 },
  'src/features/agent-schedules/columns.tsx': { a: 3 },
  'src/features/agent-sharing/Members.tsx': { a: 1 },
  'src/features/agent-sharing/ReviewItems.tsx': { a: 1 },
  'src/features/agnes-features/parts.tsx': { a: 1 },
  'src/features/artifact-access/AccessRequestPage.tsx': { a: 1 },
  'src/features/artifacts-filters/ArtifactExamples.tsx': { a: 8 },
  'src/features/artifacts-filters/ArtifactsFiltersPage.tsx': { a: 4 },
  'src/features/artifacts-filters/columns.tsx': { a: 6 },
  'src/features/artifacts-filters/ContentSystems.tsx': { a: 5 },
  'src/features/artifacts-filters/DesignSystems.tsx': { a: 3 },
  'src/features/artifacts-filters/Menus.tsx': { a: 2 },
  'src/features/artifacts-filters/NewArtifactDialog.tsx': { a: 1 },
  'src/features/artifacts-filters/WatchChannelDialog.tsx': { a: 3 },
  'src/features/catalog-package-detail/HeaderActions.tsx': { a: 1 },
  'src/features/catalog-package-detail/sections.tsx': { a: 3 },
  'src/features/catalog-recipe-detail/HeaderActions.tsx': { a: 1 },
  'src/features/catalog-recipe-detail/sections.tsx': { a: 1 },
  'src/features/catalog-table-detail/HeaderActions.tsx': { a: 1 },
  'src/features/catalog-table-detail/SamplePreviewModal.tsx': { a: 1 },
  'src/features/certified-queries/CertifyForm.tsx': { label: 1 },
  'src/features/connection-detail/sections.tsx': { a: 2 },
  'src/features/data-app-detail/sections.tsx': { a: 1 },
  'src/features/data-apps-index/columns.tsx': { a: 2 },
  'src/features/data-package-builder/GroupPicker.tsx': { a: 1 },
  'src/features/data-package-detail/header.tsx': { a: 2 },
  'src/features/data-package-detail/sections.tsx': { a: 4 },
  'src/features/data-packages-index/columns.tsx': { a: 4 },
  'src/features/datasource-credentials/sections.tsx': { a: 6 },
  'src/features/issues/attachmentPlaceholders.tsx': { a: 1 },
  'src/features/knowledge-digests/columns.tsx': { button: 2 },
  'src/features/knowledge-digests/EditDigestModal.tsx': {
    button: 2,
    input: 2,
    label: 4,
    select: 1,
    textarea: 1,
  },
  'src/features/linked-apps/GroupPicker.tsx': { a: 1 },
  'src/features/linked-apps/ServerSection.tsx': { a: 2 },
  'src/features/login/EmailLoginPage.tsx': { a: 1 },
  'src/features/login/LoginPage.tsx': { a: 1 },
  'src/features/login/PasswordLoginPage.tsx': { a: 2 },
  'src/features/marketplace-guide/guides.tsx': { a: 1 },
  'src/features/marketplaces/columns.tsx': { a: 1 },
  'src/features/marketplaces/DetailsSheet.tsx': { a: 1 },
  'src/features/marketplaces/HeaderLinks.tsx': { a: 1 },
  'src/features/marketplaces/ungranted.tsx': { a: 1 },
  'src/features/mcp-source-detail/sections.tsx': { a: 1 },
  'src/features/mcp-sources/CatalogBrowse.tsx': { a: 1 },
  'src/features/mcp-sources/CatalogPanel.tsx': { a: 2 },
  'src/features/mcp-sources/columns.tsx': { a: 2, button: 2 },
  'src/features/mcp-sources/ConnectSteps.tsx': { a: 6 },
  'src/features/mcp-sources/EmptyMessage.tsx': { a: 1 },
  'src/features/mcp-tool-grants/ToolSummary.tsx': { a: 1 },
  'src/features/me-activity/sections.tsx': { a: 1 },
  'src/features/metrics/ApprovalEditor.tsx': { label: 1 },
  'src/features/metrics/useCertificationQueue.tsx': { a: 2 },
  'src/features/my-connections/ConnectionCard.tsx': { a: 2 },
  'src/features/my-connections/SourceCredentialCard.tsx': { a: 1 },
  'src/features/notifications/InboxPage.tsx': { kbd: 4 },
  'src/features/notifications/PageLink.tsx': { a: 2 },
  'src/features/notifications/panels/MentionPanel.tsx': { a: 1, label: 1 },
  'src/features/notifications/panels/SharePanel.tsx': { a: 1 },
  'src/features/personal-agent/sections.tsx': { a: 1 },
  'src/features/privacy/PrivacyPage.tsx': { a: 1 },
  'src/features/semantic-layer/parts.tsx': { a: 8 },
  'src/features/semantic-object-detail/header.tsx': { a: 1 },
  'src/features/semantic-sources/columns.tsx': { a: 1 },
  'src/features/setup/sections.tsx': { a: 6 },
  'src/features/share-dialog/ShareDialog.tsx': { label: 1 },
  'src/features/store-lint/columns.tsx': { a: 1, button: 1 },
  'src/features/store-lint/Toolbar.tsx': { button: 2 },
  'src/features/store-submission-detail/header.tsx': { a: 1 },
  'src/features/store-submission-detail/sections.tsx': { a: 3 },
  'src/features/store-submissions/columns.tsx': { a: 1, button: 1 },
  'src/features/store-submissions/Pagination.tsx': { button: 2 },
  'src/features/studio-suggestions/columns.tsx': { button: 2 },
  'src/features/studio/columns.tsx': { a: 1 },
  'src/features/sync/columns.tsx': { a: 1 },
  'src/features/tokens/columns.tsx': { button: 1 },
  'src/features/user-memory/MemoryControls.tsx': { a: 1 },
  'src/features/wallet/allowances/AllowanceForm.tsx': { label: 1 },
  'src/features/wallet/assist/AskAgentLink.tsx': { a: 1 },
  'src/features/wallet/detail/merchant.tsx': { a: 1 },
  'src/features/wallet/mandates/MandatesPanel.tsx': { a: 1 },
  'src/features/wallet/merchants/columns.tsx': { a: 1 },
  'src/features/wallet/notices/columns.tsx': { details: 1 },
  'src/features/wallet/notices/NoticeWorkflow.tsx': { label: 1 },
  'src/features/wallet/overview/AttentionQueue.tsx': { a: 4, label: 1 },
  'src/features/wallet/overview/FundingGuidance.tsx': { a: 1 },
  'src/features/wallet/overview/MetricCard.tsx': { a: 1 },
  'src/features/wallet/overview/OverviewPanel.tsx': { a: 2, details: 1 },
  'src/features/wallet/overview/SpendChart.tsx': { details: 1 },
  'src/features/wallet/overview/TopLists.tsx': { a: 3 },
  'src/features/wallet/purchase-detail/sections.tsx': { a: 1, details: 1 },
  'src/features/wallet/purchases/columns.tsx': { a: 1 },
  'src/features/wallet/purchases/PurchasesPanel.tsx': { a: 1 },
  'src/features/wallet/purchases/SpaLink.tsx': { a: 1 },
  'src/features/wallet/reconciliation/LedgerSection.tsx': { a: 2 },
  'src/features/wallet/reconciliation/ReconciliationPanel.tsx': { a: 1 },
  'src/features/wallet/settings/AccessSettings.tsx': { a: 1 },
  'src/features/wallet/shell/WalletNav.tsx': { a: 1 },
  'src/features/wallet/ui/Address.tsx': { a: 1 },
  'src/features/wallet/ui/Identity.tsx': { a: 1 },
  'src/features/wallet/ui/MetricLabel.tsx': { a: 1 },
  'src/features/wallet/ui/ReasonField.tsx': { label: 1 },
  'src/routes/admin/agents/index.tsx': { a: 1 },
  'src/routes/admin/data-packages/index.tsx': { a: 1 },
  'src/routes/admin/database.tsx': { a: 1 },
  'src/routes/admin/extraction.tsx': { a: 1 },
  'src/routes/admin/issues.tsx': { a: 1 },
  'src/routes/admin/knowledge-digests.tsx': { a: 1 },
  'src/routes/admin/mcp-tools/$tool_id/grants.tsx': { a: 1 },
  'src/routes/admin/ontology.tsx': { a: 1 },
  'src/routes/admin/semantic-layer.tsx': { a: 2 },
  'src/routes/admin/semantic-sources.tsx': { a: 1 },
  'src/routes/admin/store/index.tsx': { a: 1 },
  'src/routes/admin/studio/index.tsx': { a: 1 },
  'src/routes/admin/sync.tsx': { a: 1 },
  'src/routes/admin/tables.tsx': { a: 1 },
  'src/routes/admin/users.tsx': { a: 3 },
  'src/routes/agents/schedules.tsx': { a: 1 },
  'src/routes/chats/index.tsx': { a: 1 },
  'src/routes/documentation/$slug.tsx': { a: 3 },
  'src/routes/documentation/api.tsx': { a: 3 },
  'src/routes/documentation/index.tsx': { a: 2 },
  'src/routes/features/$slug.tsx': { a: 3 },
  'src/routes/features/index.tsx': { a: 2 },
  'src/routes/features/whats-new.tsx': { a: 3 },
  'src/routes/mcp-connect.tsx': { a: 1 },
  'src/routes/news.tsx': { a: 1 },
  'src/routes/semantic-layer/index.tsx': { a: 1 },
  'src/routes/setup-advanced.tsx': { a: 1 },
  'src/routes/store/examples.tsx': { a: 1 },
}
const PAGE_STYLESHEETS = 13
const PATTERN_STYLESHEETS = new Set(['css/filter_toolbar.css'])

const nativeElementCounts: Record<string, TagCounts> = baseline.native_elements

function tagCounts(tags: (string | undefined)[]): TagCounts {
  const counts: TagCounts = {}
  for (const tag of tags) if (tag) counts[tag] = (counts[tag] ?? 0) + 1
  return Object.fromEntries(Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)))
}

async function countNativeElements(files: string[]) {
  const probe = join(WEB, 'src/features/probe/probe.tsx')
  const { rules } = await new ESLint({ cwd: WEB }).calculateConfigForFile(probe)
  const eslint = new ESLint({
    cwd: WEB,
    overrideConfig: { rules: { 'no-restricted-syntax': rules['no-restricted-syntax'] } },
  })
  const results = await eslint.lintFiles(files)
  return Object.fromEntries(
    results.map((result) => [
      relative(WEB, result.filePath),
      tagCounts(result.messages.map((m) => /instead of a native <(\w+)>/.exec(m.message)?.[1])),
    ]),
  )
}

describe('design-system baseline', () => {
  it('holds exactly the native form and table elements each listed file still renders', async () => {
    const found = await countNativeElements(Object.keys(nativeElementCounts))
    expect(
      found,
      'a new native element is refused, even one that replaces another tag; after removing one lower its count, and drop the tag or file at 0',
    ).toEqual(nativeElementCounts)
  }, 30_000)

  it('only shrinks the native-element baseline, file by file', () => {
    const grown = Object.entries(nativeElementCounts).flatMap(([file, tags]) =>
      Object.entries(tags)
        .filter(([tag, n]) => n > (NATIVE_ELEMENT_CEILING[file]?.[tag] ?? 0))
        .map(([tag, n]) => `${file} <${tag}>: ${n} > ${NATIVE_ELEMENT_CEILING[file]?.[tag] ?? 0}`),
    )
    expect(
      grown,
      'a file may not join the baseline or raise its count; compose it from @keboola/design and web/src/patterns',
    ).toEqual([])
  })

  it('refuses page CSS imported statically or dynamically', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const results = await eslint.lintText(
      "import './page.css'\nexport const load = () => import('./page.css?inline')\n",
      { filePath: join(WEB, 'src/features/probe/probe.ts') },
    )
    expect(results[0]?.messages.map((m) => m.ruleId)).toEqual([
      'no-restricted-syntax',
      'no-restricted-syntax',
    ])
  })

  it('refuses a grey badge only where gray can become its colour', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const cases = [
      ['<Badge color="gray" />', 1],
      ["<Badge color={'gray'} />", 1],
      ['<Badge color={`gray`} />', 1],
      ["<Badge color={on ? 'gray' : 'green'} />", 1],
      ["<Badge color={on ? 'green' : off ? 'blue' : 'gray'} />", 1],
      ["<Badge color={tone || 'gray'} />", 1],
      ["<Badge color={enabled ? tone || 'gray' : 'blue'} />", 1],
      ["<Badge color={(tone ?? (on ? 'green' : 'gray')) as string} />", 1],
      ['<Badge color="gray-inverse" />', 0],
      ['<Badge color={tone} />', 0],
      ["<Badge color={tone === 'gray' ? 'gray-inverse' : 'blue-inverse'} />", 0],
      ["<Badge color={toneOf('gray')} />", 0],
    ] as const
    const found = await Promise.all(
      cases.map(async ([jsx]) => {
        const [result] = await eslint.lintText(
          `import { Badge } from '@keboola/design'\nexport const P = ({ on, off, enabled, tone, toneOf }: any) => ${jsx}\n`,
          { filePath: join(WEB, 'src/features/probe/Probe.tsx') },
        )
        return result?.messages.filter((m) => m.ruleId === 'agnes/no-low-contrast-badge').length
      }),
    )
    expect(found).toEqual(cases.map(([, count]) => count))
  })

  it('refuses an outline Button and a Cancel that is not invisible', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const cases = [
      ['<Button variant="outline">Edit</Button>', 1],
      ["<Button variant={on ? 'primary' : 'outline'}>Edit</Button>", 1],
      ['<Button variant="secondary">Edit</Button>', 0],
      ['<Button variant="secondary">Cancel</Button>', 1],
      ['<Button>Cancel</Button>', 1],
      ['<Button variant="invisible">Keep editing</Button>', 0],
      ['<Button variant="invisible"> Cancel </Button>', 0],
      ["<Button variant={on ? 'invisible' : 'secondary'}>Cancel</Button>", 1],
      ['<Button variant="danger">Cancel migration</Button>', 0],
      ['<Button variant={`outline`}>Edit</Button>', 1],
      ['<Button variant="secondary">{\'Cancel\'}</Button>', 1],
      ['<Button variant="invisible">{`Cancel`}</Button>', 0],
    ] as const
    const found = await Promise.all(
      cases.map(async ([jsx]) => {
        const [result] = await eslint.lintText(
          `import { Button } from '@keboola/design'\nexport const P = ({ on }: any) => ${jsx}\n`,
          { filePath: join(WEB, 'src/features/probe/Probe.tsx') },
        )
        return result?.messages.filter((m) => m.ruleId === 'agnes/button-variant').length
      }),
    )
    expect(found).toEqual(cases.map(([, count]) => count))
  })

  it('refuses a page stylesheet the baseline does not already hold', () => {
    const frozen = baseline.stylesheets as Record<string, string[]>
    const added = manifest.routes.flatMap((route) =>
      ((route as { stylesheets?: string[] }).stylesheets ?? [])
        .filter((sheet) => !PATTERN_STYLESHEETS.has(sheet))
        .filter((sheet) => !(frozen[route.path] ?? []).includes(sheet))
        .map((sheet) => `${route.path} → ${sheet}`),
    )
    expect(
      added,
      'compose the page from @keboola/design components and web/src/patterns instead of page CSS',
    ).toEqual([])
  })

  it('drops a frozen stylesheet once its route stops listing it', () => {
    const current = new Map(
      manifest.routes.map((route) => [
        route.path,
        (route as { stylesheets?: string[] }).stylesheets ?? [],
      ]),
    )
    const stale = Object.entries(baseline.stylesheets as Record<string, string[]>).flatMap(
      ([path, sheets]) =>
        sheets.filter((sheet) => !current.get(path)?.includes(sheet)).map((s) => `${path} → ${s}`),
    )
    expect(stale, 'remove these entries from design-system-baseline.json').toEqual([])
    const total = Object.values(baseline.stylesheets).flat().length
    expect(
      total,
      `the baseline may only shrink; after removing entries lower PAGE_STYLESHEETS to ${total}`,
    ).toBe(PAGE_STYLESHEETS)
  })
})
