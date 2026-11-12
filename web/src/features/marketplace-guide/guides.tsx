import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import type { PageHeaderProps, QueryLike } from '../../patterns'

export type GuideKind = 'curated' | 'flea'

export interface MarketplaceGuide {
  kind: GuideKind
  title: string
  markdown: string
}

export const GUIDE_TITLES: Record<GuideKind, string> = {
  curated: 'Submit a skill or plugin to Curated Marketplace',
  flea: 'Upload to Flea Market',
}

function curatedMarkdown(brand: string): string {
  return `1. **Find a Curator.** Each plugin in the Curated Marketplace lists its curator on its detail page. Reach out to any curator whose published work overlaps with what you're shipping — they're the most likely owner. The *See all curators →* link on the [Curated tab](/marketplace?tab=curated) is the directory entry.

   If no curator's domain matches, ask the ${brand} platform team — they'll either adopt the submission or steer it to the right person.

2. **Hand off your skill or plugin.** Share the source repo (or a zipped bundle) plus a one-paragraph intro covering *what it does*, *who it's for*, and *what data it touches*. The curator runs it through the review bar (manifest sanity, prompt-injection surface, doc completeness, telemetry posture).

3. **Curator publishes.** Once they accept, the curator commits the manifest entry to the curated repo. Your plugin appears on the Curated tab on the next nightly catalog sync (within ~24 h of merge).

   Iteration after publish goes through the same curator — they own the entry's lifecycle (version bumps, deprecation, takedown).

> [!TIP]
> **Want it live in minutes instead of days?** The **Flea Market** is the self-service shelf — anyone in the company can upload a skill, agent, or plugin without going through a curator. Same Claude Code reach, faster path, lighter review bar (automated guardrails only; no human gatekeeper). [Submit a skill to Flea Market →](/marketplace/guide/flea)
`
}

const FLEA_MARKDOWN = `1. **Package what you're shipping.** A skill is a single \`SKILL.md\` (front-matter + body); an agent is an \`AGENT.md\`; a plugin is a folder with a \`plugin.json\` manifest and any commands / agents / skills it bundles. Zip the folder (or point at a git URL containing it).

   If you're starting fresh, the [format guide](/marketplace/format-guide) documents each shape with copy-pasteable examples.

2. **Upload via the form.** Head to [\`/store/new\`](/store/new). Drop the zip (or paste the git URL), fill the metadata form (name, short description, what data it touches, who it's for), submit.

   The *+ Upload* button on the Flea Market tab is the same form.

3. **Automated review.** Server runs content-quality checks (manifest completeness, prose length, distinct-word floor) and a prompt-injection scan. Most submissions pass within seconds. Failures surface inline with the exact field to fix.

4. **Published.** Once green, your submission goes live on the Flea Market tab immediately — no nightly-sync delay. Iteration goes through the same form: upload a new version, the form recognizes the slug and bumps the version pointer.
`

export function guideQuery(kind: GuideKind, brand: string): QueryLike<MarketplaceGuide> {
  return {
    data: {
      kind,
      title: GUIDE_TITLES[kind],
      markdown: kind === 'curated' ? curatedMarkdown(brand) : FLEA_MARKDOWN,
    },
    isPending: false,
    isError: false,
  }
}

function LinkButton({
  href,
  variant,
  children,
}: {
  href: string
  variant: 'primary' | 'secondary'
  children: ReactNode
}) {
  return (
    <Button asChild variant={variant}>
      <AppLink href={href}>{children}</AppLink>
    </Button>
  )
}

const LEDES: Record<GuideKind, ReactNode> = {
  curated: (
    <>
      Curated Marketplace submissions go through <strong>Named Curators</strong> — folks accountable
      for keeping the bar (security, telemetry hygiene, documentation) consistent across what ships
      on this shelf.
    </>
  ),
  flea: (
    <>
      The Flea Market is self-service. Anyone in the company can upload a skill, agent, or plugin —
      no curator handoff, no review queue. Automated guardrails check the manifest, content quality,
      and prompt-injection surface at submission time.
    </>
  ),
}

const ACTIONS: Record<GuideKind, ReactNode> = {
  curated: (
    <LinkButton href="/marketplace/guide/flea" variant="primary">
      Submit a skill to Flea Market →
    </LinkButton>
  ),
  flea: (
    <>
      <LinkButton href="/marketplace/guide/curated" variant="secondary">
        How curated publishing works →
      </LinkButton>
      <LinkButton href="/store/new" variant="primary">
        + Upload to Flea Market
      </LinkButton>
    </>
  ),
}

export function guideHeader(guide: MarketplaceGuide): PageHeaderProps {
  return {
    eyebrow: 'Marketplace',
    title: guide.title,
    subtitle: LEDES[guide.kind],
    back:
      guide.kind === 'curated'
        ? { href: '/marketplace?tab=curated', label: 'Back to Curated Marketplace' }
        : { href: '/marketplace?tab=flea', label: 'Back to Flea Market' },
    actions: ACTIONS[guide.kind],
  }
}
