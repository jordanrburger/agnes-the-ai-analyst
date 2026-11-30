import { Badge } from '@keboola/design'
import {
  CodeBlock,
  CopyValue,
  FactList,
  KindTile,
  ListRow,
  ResultTable,
  Timestamp,
  type DetailSection,
  type Fact,
  type PageHeaderFact,
} from '../../patterns'
import { ProseHtml, type ServerSanitizedHtml } from '../../patterns/ProseView'
import { compactNumber, videoEmbed } from './model'
import type { InnerItemSummary, MarketplaceView, Telemetry } from './types'
import { formatBytes } from '../../patterns/numberFormat'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const VIDEO_FRAME = { width: '100%', aspectRatio: '16 / 9', border: 0 } as const

function Video({ url }: { url: string }) {
  const embed = videoEmbed(url)
  if (embed.kind === 'iframe')
    return (
      <iframe
        src={embed.src}
        title={embed.title}
        style={VIDEO_FRAME}
        allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
        referrerPolicy="strict-origin-when-cross-origin"
        allowFullScreen
      />
    )
  if (embed.kind === 'file')
    return <video controls preload="metadata" src={embed.src} style={VIDEO_FRAME} />
  return (
    <AppLink href={embed.href} external className={TEXT_LINK}>
      Watch on external site
    </AppLink>
  )
}

function trendText(trend: number): string {
  return `${trend >= 0 ? '+' : '−'}${Math.abs(Math.round(trend))}%`
}

export function telemetryFacts(t: Telemetry): PageHeaderFact[] {
  if (t.installed === 0 && t.calls === 0) return []
  return [
    {
      label: 'Active',
      value: compactNumber(t.activeUsers),
      hint: `${t.activeUsers} users invoked it in the last 30 days`,
    },
    {
      label: 'Calls',
      value: compactNumber(t.calls),
      hint: `${t.calls} invocations in the last 30 days`,
    },
    ...(t.trend !== null
      ? [
          {
            label: 'Trend',
            value: trendText(t.trend),
            hint: 'Week-over-week change in invocations',
          },
        ]
      : []),
    { label: 'Installed', value: compactNumber(t.installed), hint: t.installedHint },
  ]
}

function innerMeta(item: InnerItemSummary): string | undefined {
  if (item.parent_stack_count === 0 && item.invocations_30d === 0) return undefined
  return `${compactNumber(item.distinct_users_30d)} active · ${compactNumber(item.invocations_30d)} calls`
}

function InnerRows({ items, kind }: { items: InnerItemSummary[]; kind: 'skill' | 'agent' }) {
  return (
    <>
      {items.map((item) =>
        item.detail_url ? (
          <ListRow
            key={item.name}
            href={item.detail_url}
            mark={<KindTile kind={kind} size={28} />}
            title={item.name}
            sub={item.description || undefined}
            meta={innerMeta(item)}
          />
        ) : (
          <ListRow
            key={item.name}
            interactive={false}
            mark={<KindTile kind={kind} size={28} />}
            title={item.name}
            sub={item.description || undefined}
            meta={innerMeta(item)}
          />
        ),
      )}
    </>
  )
}

function structureSections(view: MarketplaceView): DetailSection[] {
  const sections: DetailSection[] = []
  if (view.skills.length > 0)
    sections.push({
      id: 'structure-skills',
      title: `Skills · ${view.skills.length}`,
      frame: false,
      body: <InnerRows items={view.skills} kind="skill" />,
    })
  if (view.agents.length > 0)
    sections.push({
      id: 'structure-agents',
      title: `Agents · ${view.agents.length}`,
      frame: false,
      body: <InnerRows items={view.agents} kind="agent" />,
    })
  if (view.commands.length > 0)
    sections.push({
      id: 'structure-commands',
      title: `Commands · ${view.commands.length}`,
      frame: false,
      body: (
        <ResultTable
          label="Commands"
          columns={['Name', 'Description']}
          rows={view.commands.map((c) => [c.name, c.description ?? ''])}
        />
      ),
    })
  if (view.hooks.length > 0)
    sections.push({
      id: 'structure-hooks',
      title: `Hooks · ${view.hooks.length}`,
      frame: false,
      body: (
        <ResultTable
          label="Hooks"
          columns={['Name', 'Event', 'Description']}
          rows={view.hooks.map((h) => [h.name, h.event ?? '—', h.description ?? ''])}
        />
      ),
    })
  if (view.mcps.length > 0)
    sections.push({
      id: 'structure-mcps',
      title: `MCP servers · ${view.mcps.length}`,
      frame: false,
      body: (
        <ResultTable
          label="MCP servers"
          columns={['Name', 'Type', 'Description']}
          rows={view.mcps.map((m) => [m.name, m.type ?? '—', m.description ?? ''])}
        />
      ),
    })
  return sections
}

const ORIGIN_LABEL: Record<string, string> = { built_in: 'Built in', added: 'Added' }

export function mainSections(view: MarketplaceView): DetailSection[] {
  const sections: DetailSection[] = []
  const description = view.descriptionHtml ? (
    <ProseHtml html={view.descriptionHtml as ServerSanitizedHtml} />
  ) : view.description ? (
    <p>{view.description}</p>
  ) : null
  if (description || view.invocation)
    sections.push({
      id: 'description',
      title: view.kind === 'plugin' ? 'What it does' : 'Description',
      frame: false,
      body: (
        <>
          {description}
          {view.invocation && (
            <CopyValue label="How to call it in Claude Code" value={view.invocation.copy} />
          )}
        </>
      ),
    })
  if (view.useCases.length > 0)
    sections.push({
      id: 'use-cases',
      title: 'When to use it',
      frame: false,
      body: (
        <>
          {view.useCases.map((uc) => (
            <ListRow
              key={uc.title}
              interactive={false}
              title={uc.title}
              sub={uc.description}
              note={<CodeBlock label={`Prompt: ${uc.title}`} code={uc.prompt} />}
              clamp={0}
            />
          ))}
        </>
      ),
    })
  if (view.sample)
    sections.push({
      id: 'sample',
      title: 'Example',
      frame: false,
      body: (
        <FactList
          facts={[
            { label: 'You', value: view.sample.user },
            {
              label: 'Claude',
              value: <ProseHtml html={view.sample.assistant_html as ServerSanitizedHtml} />,
            },
          ]}
        />
      ),
    })
  if (view.whenToUseHtml)
    sections.push({
      id: 'when-to-use',
      title: 'When to use this',
      frame: false,
      body: <ProseHtml html={view.whenToUseHtml as ServerSanitizedHtml} />,
    })
  if (view.videoUrl)
    sections.push({
      id: 'video',
      title: 'Demo video',
      frame: false,
      body: <Video url={view.videoUrl} />,
    })
  if (view.docs.length > 0)
    sections.push({
      id: 'docs',
      title: 'Documentation',
      frame: false,
      body: (
        <>
          {view.docs.map((doc) => (
            <ListRow
              key={doc.url}
              href={doc.url}
              newTab
              mark={<KindTile kind="doc" size={28} />}
              title={doc.name}
            />
          ))}
        </>
      ),
    })
  if (view.contentSystems.length > 0)
    sections.push({
      id: 'content-systems',
      title: 'Content systems',
      frame: false,
      description: `Ways of composing and writing an artifact. The built-in ones are available to everyone; ask for one by name when you publish, or pass its reference as --content-system. ${
        view.install?.installed
          ? 'Added: your local Claude Code has these guides too.'
          : 'Add this plugin to get these guides in your local Claude Code too.'
      }`,
      body: (
        <>
          {view.contentSystems.map((cs) => (
            <ListRow
              key={cs.ref}
              interactive={false}
              title={cs.title}
              trailing={<Badge color="gray-inverse">{ORIGIN_LABEL[cs.origin] ?? cs.origin}</Badge>}
              sub={[
                cs.purpose,
                cs.when_to_use ? `When to use: ${cs.when_to_use}` : null,
                cs.outline.length > 0 ? `Outline: ${cs.outline.join(' → ')}` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
              note={cs.ref}
              clamp={0}
            />
          ))}
        </>
      ),
    })
  sections.push(...structureSections(view))
  if (view.files.length > 0)
    sections.push({
      id: 'files',
      title: `Files · ${view.files.length}`,
      frame: false,
      body: (
        <>
          {view.files.map((f) => (
            <ListRow key={f.path} interactive={false} title={f.path} meta={formatBytes(f.size)} />
          ))}
        </>
      ),
    })
  return sections
}

export function detailFacts(view: MarketplaceView): Fact[] {
  const t = view.telemetry
  const facts: Fact[] = []
  if (view.author)
    facts.push({
      label: view.author.label,
      value: view.author.name ?? 'Not set',
      tone: view.author.name ? undefined : 'warn',
    })
  if (view.parent) facts.push({ label: 'Parent plugin', value: view.parent.label })
  if (view.category) facts.push({ label: 'Category', value: view.category })
  if (view.releasedAt)
    facts.push({ label: 'Released', value: <Timestamp value={view.releasedAt} /> })
  if (view.updatedAt) facts.push({ label: 'Updated', value: <Timestamp value={view.updatedAt} /> })
  if (t.activeDays > 0) {
    if (t.lastUsed)
      facts.push({ label: 'Last used', value: <Timestamp value={t.lastUsed} dateOnly /> })
    facts.push({ label: 'Active days', value: `${t.activeDays} of ${t.seriesDays}` })
  }
  if (view.versionLabel) facts.push({ label: 'Version', value: view.versionLabel })
  if (view.bundleSize !== null)
    facts.push({ label: 'Bundle size', value: formatBytes(view.bundleSize) })
  return facts
}
