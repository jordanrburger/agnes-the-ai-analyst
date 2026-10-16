import { ESLint } from 'eslint'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import baseline from '../design-system-baseline.json'
import { routeRecords } from '../gates/lib/pageRegistry'

const manifest = { routes: routeRecords() }

const WEB = join(__dirname, '..')
const NATIVE_ELEMENT_CEILING: Record<string, number> = {
  'src/features/admin-adoption/sections.tsx': 1,
  'src/features/admin-agents/AgentPanel.tsx': 1,
  'src/features/admin-agents/columns.tsx': 4,
  'src/features/admin-agents/PendingBlock.tsx': 1,
  'src/features/admin-news/DraftPanel.tsx': 2,
  'src/features/admin-prompts/repository.tsx': 1,
  'src/features/admin-server-config/BrandPreview.tsx': 1,
  'src/features/admin-server-config/connections/dataSources.tsx': 2,
  'src/features/admin-server-config/connections/operations.tsx': 1,
  'src/features/admin-server-config/connections/signOn.tsx': 1,
  'src/features/admin-session-detail/sections.tsx': 2,
  'src/features/admin-sessions/columns.tsx': 1,
  'src/features/admin-user-detail/sections.tsx': 7,
  'src/features/admin-users/columns.tsx': 2,
  'src/features/admin-users/dialogs.tsx': 1,
  'src/features/agent-schedules/columns.tsx': 3,
  'src/features/agent-sharing/Members.tsx': 1,
  'src/features/agent-sharing/ReviewItems.tsx': 1,
  'src/features/agnes-features/parts.tsx': 1,
  'src/features/artifact-access/AccessRequestPage.tsx': 1,
  'src/features/artifacts-filters/ArtifactExamples.tsx': 8,
  'src/features/artifacts-filters/ArtifactsFiltersPage.tsx': 4,
  'src/features/artifacts-filters/columns.tsx': 6,
  'src/features/artifacts-filters/ContentSystems.tsx': 5,
  'src/features/artifacts-filters/DesignSystems.tsx': 3,
  'src/features/artifacts-filters/Menus.tsx': 2,
  'src/features/artifacts-filters/NewArtifactDialog.tsx': 1,
  'src/features/artifacts-filters/WatchChannelDialog.tsx': 3,
  'src/features/catalog-package-detail/HeaderActions.tsx': 1,
  'src/features/catalog-package-detail/sections.tsx': 3,
  'src/features/catalog-recipe-detail/HeaderActions.tsx': 1,
  'src/features/catalog-recipe-detail/sections.tsx': 1,
  'src/features/catalog-table-detail/HeaderActions.tsx': 1,
  'src/features/catalog-table-detail/SamplePreviewModal.tsx': 1,
  'src/features/certified-queries/CertifyForm.tsx': 1,
  'src/features/connection-detail/sections.tsx': 2,
  'src/features/data-app-detail/sections.tsx': 1,
  'src/features/data-apps-index/columns.tsx': 2,
  'src/features/data-package-builder/GroupPicker.tsx': 1,
  'src/features/data-package-detail/header.tsx': 2,
  'src/features/data-package-detail/sections.tsx': 4,
  'src/features/data-packages-index/columns.tsx': 4,
  'src/features/datasource-credentials/sections.tsx': 6,
  'src/features/issues/attachmentPlaceholders.tsx': 1,
  'src/features/knowledge-digests/columns.tsx': 2,
  'src/features/knowledge-digests/EditDigestModal.tsx': 10,
  'src/features/linked-apps/GroupPicker.tsx': 1,
  'src/features/linked-apps/ServerSection.tsx': 2,
  'src/features/login/EmailLoginPage.tsx': 1,
  'src/features/login/LoginPage.tsx': 1,
  'src/features/login/PasswordLoginPage.tsx': 2,
  'src/features/marketplace-guide/guides.tsx': 1,
  'src/features/marketplaces/columns.tsx': 1,
  'src/features/marketplaces/DetailsSheet.tsx': 1,
  'src/features/marketplaces/HeaderLinks.tsx': 1,
  'src/features/marketplaces/ungranted.tsx': 1,
  'src/features/mcp-source-detail/sections.tsx': 1,
  'src/features/mcp-sources/CatalogBrowse.tsx': 1,
  'src/features/mcp-sources/CatalogPanel.tsx': 2,
  'src/features/mcp-sources/columns.tsx': 4,
  'src/features/mcp-sources/ConnectSteps.tsx': 6,
  'src/features/mcp-sources/EmptyMessage.tsx': 1,
  'src/features/mcp-tool-grants/ToolSummary.tsx': 1,
  'src/features/me-activity/sections.tsx': 1,
  'src/features/metrics/ApprovalEditor.tsx': 1,
  'src/features/metrics/useCertificationQueue.tsx': 2,
  'src/features/my-connections/ConnectionCard.tsx': 2,
  'src/features/my-connections/SourceCredentialCard.tsx': 1,
  'src/features/notifications/InboxPage.tsx': 4,
  'src/features/notifications/PageLink.tsx': 2,
  'src/features/notifications/panels/MentionPanel.tsx': 2,
  'src/features/notifications/panels/SharePanel.tsx': 1,
  'src/features/personal-agent/sections.tsx': 1,
  'src/features/privacy/PrivacyPage.tsx': 1,
  'src/features/semantic-layer/parts.tsx': 8,
  'src/features/semantic-object-detail/header.tsx': 1,
  'src/features/semantic-sources/columns.tsx': 1,
  'src/features/setup/sections.tsx': 6,
  'src/features/share-dialog/ShareDialog.tsx': 1,
  'src/features/store-lint/columns.tsx': 2,
  'src/features/store-lint/Toolbar.tsx': 2,
  'src/features/store-submission-detail/header.tsx': 1,
  'src/features/store-submission-detail/sections.tsx': 3,
  'src/features/store-submissions/columns.tsx': 2,
  'src/features/store-submissions/Pagination.tsx': 2,
  'src/features/studio-suggestions/columns.tsx': 2,
  'src/features/studio/columns.tsx': 1,
  'src/features/sync/columns.tsx': 1,
  'src/features/tokens/columns.tsx': 1,
  'src/features/user-memory/MemoryControls.tsx': 1,
  'src/features/wallet/allowances/AllowanceForm.tsx': 1,
  'src/features/wallet/assist/AskAgentLink.tsx': 1,
  'src/features/wallet/detail/merchant.tsx': 1,
  'src/features/wallet/mandates/MandatesPanel.tsx': 1,
  'src/features/wallet/merchants/columns.tsx': 1,
  'src/features/wallet/notices/columns.tsx': 1,
  'src/features/wallet/notices/NoticeWorkflow.tsx': 1,
  'src/features/wallet/overview/AttentionQueue.tsx': 5,
  'src/features/wallet/overview/FundingGuidance.tsx': 1,
  'src/features/wallet/overview/MetricCard.tsx': 1,
  'src/features/wallet/overview/OverviewPanel.tsx': 3,
  'src/features/wallet/overview/SpendChart.tsx': 1,
  'src/features/wallet/overview/TopLists.tsx': 3,
  'src/features/wallet/purchase-detail/sections.tsx': 2,
  'src/features/wallet/purchases/columns.tsx': 1,
  'src/features/wallet/purchases/PurchasesPanel.tsx': 1,
  'src/features/wallet/purchases/SpaLink.tsx': 1,
  'src/features/wallet/reconciliation/LedgerSection.tsx': 2,
  'src/features/wallet/reconciliation/ReconciliationPanel.tsx': 1,
  'src/features/wallet/settings/AccessSettings.tsx': 1,
  'src/features/wallet/shell/WalletNav.tsx': 1,
  'src/features/wallet/ui/Address.tsx': 1,
  'src/features/wallet/ui/Identity.tsx': 1,
  'src/features/wallet/ui/MetricLabel.tsx': 1,
  'src/features/wallet/ui/ReasonField.tsx': 1,
  'src/routes/admin/agents/index.tsx': 1,
  'src/routes/admin/data-packages/index.tsx': 1,
  'src/routes/admin/database.tsx': 1,
  'src/routes/admin/extraction.tsx': 1,
  'src/routes/admin/issues.tsx': 1,
  'src/routes/admin/knowledge-digests.tsx': 1,
  'src/routes/admin/mcp-tools/$tool_id/grants.tsx': 1,
  'src/routes/admin/ontology.tsx': 1,
  'src/routes/admin/semantic-layer.tsx': 2,
  'src/routes/admin/semantic-sources.tsx': 1,
  'src/routes/admin/store/index.tsx': 1,
  'src/routes/admin/studio/index.tsx': 1,
  'src/routes/admin/sync.tsx': 1,
  'src/routes/admin/tables.tsx': 1,
  'src/routes/admin/users.tsx': 3,
  'src/routes/agents/schedules.tsx': 1,
  'src/routes/chats/index.tsx': 1,
  'src/routes/documentation/$slug.tsx': 3,
  'src/routes/documentation/api.tsx': 3,
  'src/routes/documentation/index.tsx': 2,
  'src/routes/features/$slug.tsx': 3,
  'src/routes/features/index.tsx': 2,
  'src/routes/features/whats-new.tsx': 3,
  'src/routes/mcp-connect.tsx': 1,
  'src/routes/news.tsx': 1,
  'src/routes/semantic-layer/index.tsx': 1,
  'src/routes/setup-advanced.tsx': 1,
  'src/routes/store/examples.tsx': 1,
}
const PAGE_STYLESHEETS = 13
const PATTERN_STYLESHEETS = new Set(['css/filter_toolbar.css'])

const nativeElementCounts = baseline.native_elements as Record<string, number>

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
      result.messages.filter((m) => m.message.includes('instead of a native')).length,
    ]),
  )
}

describe('design-system baseline', () => {
  it('holds exactly the native form and table elements each listed file still renders', async () => {
    const found = await countNativeElements(Object.keys(nativeElementCounts))
    expect(
      found,
      'a new native element is refused; after removing one lower its count, and drop the file at 0',
    ).toEqual(nativeElementCounts)
  }, 30_000)

  it('only shrinks the native-element baseline, file by file', () => {
    const grown = Object.entries(nativeElementCounts)
      .filter(([file, n]) => n > (NATIVE_ELEMENT_CEILING[file] ?? 0))
      .map(([file, n]) => `${file}: ${n} > ${NATIVE_ELEMENT_CEILING[file] ?? 0}`)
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
