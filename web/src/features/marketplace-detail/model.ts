import type {
  FleaViewer,
  InnerDetail,
  ItemKind,
  MarketplaceTarget,
  MarketplaceView,
  PluginDetail,
  Telemetry,
} from './types'

const OWNER_TODO = 'owner_todo'

export function coverWidth(url: string, width: number): string {
  if (/^((https?:)?\/\/|data:)/i.test(url)) return url
  return `${url}${url.includes('?') ? '&' : '?'}w=${width}`
}

export function compactNumber(n: number): string {
  if (!n) return '0'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
  if (n >= 1000) return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`
  return String(n)
}

function num(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

export function readTelemetry(
  raw: Record<string, unknown> | null | undefined,
  installed: number,
  installedHint: string,
): Telemetry {
  const tel = raw ?? {}
  const trend = typeof tel.trend_pct === 'number' ? tel.trend_pct : null
  const series = Array.isArray(tel.daily_series)
    ? (tel.daily_series as { day?: unknown; invocations?: unknown }[])
    : []
  const active = series.filter((p) => num(p.invocations) > 0)
  const last = active.at(-1)?.day ?? null
  return {
    activeUsers: num(tel.distinct_users_30d),
    calls: num(tel.invocations_30d),
    trend,
    installed,
    installedHint,
    activeDays: active.length,
    seriesDays: series.length,
    lastUsed: typeof last === 'string' ? last : null,
  }
}

export type VideoEmbed =
  | { kind: 'iframe'; src: string; title: string }
  | { kind: 'file'; src: string }
  | { kind: 'link'; href: string }

export function videoEmbed(url: string): VideoEmbed {
  const youtube =
    url.match(/youtube\.com\/watch\?.*v=([A-Za-z0-9_-]+)/) ??
    url.match(/youtu\.be\/([A-Za-z0-9_-]+)/) ??
    url.match(/youtube\.com\/embed\/([A-Za-z0-9_-]+)/)
  if (youtube)
    return {
      kind: 'iframe',
      src: `https://www.youtube-nocookie.com/embed/${youtube[1]}?rel=0`,
      title: 'YouTube video player',
    }
  const vimeo = url.match(/vimeo\.com\/(?:video\/)?(\d+)/)
  if (vimeo)
    return {
      kind: 'iframe',
      src: `https://player.vimeo.com/video/${vimeo[1]}`,
      title: 'Vimeo video player',
    }
  if (/\.(mp4|webm|ogg)(\?|$)/i.test(url)) return { kind: 'file', src: url }
  return { kind: 'link', href: url }
}

function parentHref(target: MarketplaceTarget): string {
  return target.source === 'curated'
    ? `/marketplace/curated/${encodeURIComponent(target.marketplaceId)}/${encodeURIComponent(target.pluginName)}`
    : `/marketplace/flea/${encodeURIComponent(target.entityId)}`
}

function trustFor(
  target: MarketplaceTarget,
  viewer: FleaViewer | null,
): MarketplaceView['trustLevel'] {
  if (target.source === 'curated') return 'org'
  return viewer?.trust_level ?? null
}

function authorName(name: string | null | undefined): string | null {
  return name && name !== OWNER_TODO ? name : null
}

function fromPlugin(
  target: MarketplaceTarget,
  d: PluginDetail,
  viewer: FleaViewer | null,
): MarketplaceView {
  const kind: ItemKind =
    target.source === 'flea' && (viewer?.type === 'skill' || viewer?.type === 'agent')
      ? viewer.type
      : 'plugin'
  const isPlugin = kind === 'plugin'
  const installed = isPlugin ? d.stack_count : d.install_count
  return {
    kind,
    target,
    title: d.display_name || d.manifest_name || d.plugin_name,
    tagline: d.tagline ?? null,
    category: d.category ?? null,
    version: d.version ?? null,
    versionLabel: d.version
      ? d.source === 'curated'
        ? `${d.marketplace_name || d.marketplace_id} v${d.version}`
        : `v${d.version}`
      : null,
    updatedAt: d.updated_at ?? null,
    releasedAt: d.released_at ?? null,
    coverUrl: d.cover_photo_url ?? null,
    videoUrl: d.video_url ?? null,
    descriptionHtml: d.description_long_html?.trim() ? d.description_long_html : null,
    description: d.description?.trim() ? d.description : null,
    useCases: d.use_cases,
    sample:
      d.sample_interaction?.user && d.sample_interaction.assistant_html
        ? d.sample_interaction
        : null,
    whenToUseHtml: null,
    docs: d.docs,
    files: d.files,
    contentSystems: d.content_systems,
    skills: d.skills,
    agents: d.agents,
    commands: d.commands,
    hooks: d.hooks,
    mcps: d.mcps,
    telemetry: readTelemetry(d.telemetry, installed, `Currently installed by ${installed} users`),
    bundleSize: d.bundle_size ?? null,
    author:
      d.source === 'curated'
        ? { label: 'Curator', name: authorName(d.author_name) }
        : d.owner_display || (!isPlugin && d.author_name)
          ? { label: 'Owner', name: d.owner_display || d.author_name || null }
          : null,
    parent: null,
    invocation:
      !isPlugin && d.manifest_name ? { shown: d.manifest_name, copy: `/${d.manifest_name}` } : null,
    install: {
      installed: d.installed,
      installable: d.installable,
      isRequired: d.is_required,
      visibility: d.visibility_status ?? null,
      prefixedName: d.prefixed_name ?? null,
    },
    trustLevel: trustFor(target, viewer),
  }
}

function fromInner(
  target: MarketplaceTarget,
  d: InnerDetail,
  viewer: FleaViewer | null,
): MarketplaceView {
  const name = d.name || target.inner!.name
  const parentLabel =
    d.parent_display_name ||
    d.manifest_name ||
    (target.source === 'curated' ? target.pluginName : d.plugin_name)
  const invocation = d.invocation
    ? { shown: d.invocation, copy: d.invocation }
    : d.manifest_name
      ? { shown: `${d.manifest_name}:${name}`, copy: `/${d.manifest_name}:${name}` }
      : null
  return {
    kind: d.kind,
    target,
    title: d.display_name || name,
    tagline: d.tagline ?? null,
    category: d.category ?? null,
    version: null,
    versionLabel: null,
    updatedAt: d.parent_updated_at ?? null,
    releasedAt: null,
    coverUrl: d.cover_photo_url ?? null,
    videoUrl: d.video_url ?? null,
    descriptionHtml: d.description_long_html?.trim() ? d.description_long_html : null,
    description: d.description?.trim() ? d.description : null,
    useCases: d.use_cases,
    sample:
      d.sample_interaction?.user && d.sample_interaction.assistant_html
        ? d.sample_interaction
        : null,
    whenToUseHtml: d.when_to_use_html?.trim() ? d.when_to_use_html : null,
    docs: d.docs,
    files: d.files,
    contentSystems: [],
    skills: [],
    agents: [],
    commands: [],
    hooks: [],
    mcps: [],
    telemetry: readTelemetry(
      d.telemetry as Record<string, unknown> | null | undefined,
      d.parent_stack_count,
      `${parentLabel} is installed by ${d.parent_stack_count} users`,
    ),
    bundleSize: d.bundle_size ?? null,
    author: {
      label: target.source === 'curated' ? 'Curator' : 'Owner',
      name: authorName(d.parent_author_name),
    },
    parent: { href: parentHref(target), label: parentLabel },
    invocation,
    install: null,
    trustLevel:
      target.source === 'curated'
        ? 'org'
        : (viewer?.trust_level ??
          (d.publisher_kind === 'organization'
            ? 'org'
            : d.verification_state === 'verified'
              ? 'verified'
              : null)),
  }
}

export function toView(
  args:
    | { target: MarketplaceTarget; plugin: PluginDetail; viewer: FleaViewer | null; inner?: never }
    | { target: MarketplaceTarget; inner: InnerDetail; viewer: FleaViewer | null; plugin?: never },
): MarketplaceView {
  return args.inner
    ? fromInner(args.target, args.inner, args.viewer)
    : fromPlugin(args.target, args.plugin, args.viewer)
}

export function kindLabel(kind: ItemKind): string {
  return kind === 'agent' ? 'Agent template' : kind === 'skill' ? 'Skill' : 'Plugin'
}

export function installBlockedReason(
  install: MarketplaceView['install'],
  source: string,
): string | null {
  if (!install || install.installed || install.isRequired) return null
  if (install.visibility && install.visibility !== 'approved' && !install.installable)
    return install.visibility === 'archived'
      ? 'Archived: it can no longer be added.'
      : 'Not approved yet: you can add it once its checks pass.'
  if (source === 'curated' && !install.installable)
    return 'No grant for any of your groups reaches this plugin: grant it to one of your groups first.'
  return null
}
