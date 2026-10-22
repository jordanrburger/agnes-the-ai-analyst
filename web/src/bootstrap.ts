import { z } from 'zod'
import type { SectionTab } from './patterns/SectionTabs'
import { matchesTemplate } from './routePattern'

const SectionTabSchema = z.object({
  label: z.string(),
  href: z.string(),
  active: z.boolean(),
  chain: z.boolean().optional(),
})

const NavEntrySchema = z.object({
  label: z.string(),
  href: z.string(),
  match: z.array(z.string()),
  gloss: z.string().nullable().optional(),
})

export const NavSchema = z.object({
  home: z.string(),
  style: z.string(),
  brand: z.object({
    name: z.string(),
    short: z.string(),
    instance: z.string(),
    logo: z.string().nullable(),
    logo_mark: z.string().nullable(),
    orb: z.string(),
  }),
  user: z.object({
    name: z.string(),
    email: z.string(),
    picture: z.string().nullable(),
    admin: z.boolean(),
    admin_paused: z.boolean(),
  }),
  can: z.record(z.string(), z.boolean()),
  bell: z.object({
    needs_you: z.number(),
    needs_you_new: z.boolean(),
    updates_unread: z.boolean(),
    label: z.string(),
  }),
  agent_attention: z.number(),
  logout: z.string(),
  admin: z
    .object({
      home: z.object({ label: z.string(), href: z.string() }),
      sections: z.array(
        z.object({
          key: z.string(),
          label: z.string(),
          icon: z.string(),
          href: z.string().nullable(),
          divider_before: z.string().nullable().optional(),
          match: z.array(z.string()),
          tabs: z.array(NavEntrySchema),
          items: z.array(NavEntrySchema),
        }),
      ),
      docs: z.array(z.object({ label: z.string(), href: z.string() })),
      attention: z.record(z.string(), z.number()),
      hints: z.record(z.string(), z.string()),
    })
    .nullable(),
})

export type Nav = z.infer<typeof NavSchema>

export const BootstrapSchema = z.object({
  user: z.object({
    id: z.string().nullable(),
    email: z.string().nullable(),
    name: z.string().nullable(),
    is_admin: z.boolean(),
    can_chat: z.boolean().optional(),
  }),
  csrf_token: z.string(),
  instance: z.object({
    name: z.string(),
    brand: z.string(),
    brand_short: z.string().optional(),
    support: z.array(z.object({ text: z.string(), href: z.string().nullable() })).optional(),
    has_logo: z.boolean().optional(),
  }),
  route: z.string(),
  routes: z.array(
    z.object({
      path: z.string(),
      spa: z.boolean(),
      // On a parameterized entry only: the literal paths the server answers ahead of it.
      literal_siblings: z.array(z.string()).optional(),
      // Only on an entry that opted in (`"section_tabs": true` in
      // web/spa-routes.json) — resolved server-side for that entry's own path.
      section_tabs: z.array(SectionTabSchema).optional(),
      detail_back: z.object({ href: z.string(), label: z.string() }).optional(),
      stylesheets: z.array(z.string()).optional(),
      app_screen: z.boolean().optional(),
    }),
  ),
  chat_return: z.object({ href: z.string(), label: z.string() }).optional(),
  artifacts: z
    .object({
      public_links: z.boolean(),
      default_visibility: z.enum(['instance', 'public']),
      host: z.string().nullable(),
      origin: z.string().nullable().optional(),
    })
    .optional(),
  password: z.object({ has_password: z.boolean() }).optional(),
  settings: z
    .object({
      memory: z.boolean(),
      watches: z.boolean(),
      personal_agent: z.boolean(),
      personal_agent_href: z.string(),
      inbox: z.boolean().optional(),
    })
    .optional(),
  memory_review: z.object({ curator: z.boolean(), metric_owner: z.boolean() }).optional(),
  agent_conversations: z.boolean().optional(),
  standing_instructions: z.boolean().optional(),
  news: z.boolean().optional(),
  graph: z.boolean().optional(),
  client_navigation: z.boolean().optional(),
  nav: NavSchema.optional(),
})

export type Bootstrap = z.infer<typeof BootstrapSchema>

/** The section tab strip for *path*, or `[]` when the route entry did not opt
    in (or is absent) — the same "nothing to render" answer `SectionTabs`
    gives an empty list. Read fresh per path so a client-side navigation
    between SPA routes still gets the right strip. *path* may be a concrete
    pathname: an exact entry wins, then a parameterized template that matches
    it, skipping the literal siblings the server answers first — the same
    precedence as `servedAsSpa`. */
export function sectionTabsFor(bootstrap: Bootstrap, path: string): SectionTab[] {
  return routeEntryFor(bootstrap, path)?.section_tabs ?? []
}

export function detailBackFor(
  bootstrap: Bootstrap,
  path: string,
): { href: string; label: string } | undefined {
  return routeEntryFor(bootstrap, path)?.detail_back
}

function routeEntryFor(bootstrap: Bootstrap, path: string) {
  return (
    bootstrap.routes.find((r) => r.path === path) ??
    bootstrap.routes.find(
      (r) => matchesTemplate(r.path, path) && !(r.literal_siblings ?? []).includes(path),
    )
  )
}

export class BootstrapMissingError extends Error {
  constructor() {
    super('#agnes-bootstrap is missing — this page was not rendered by the SPA shell')
  }
}

export function parseBootstrap(text: string): Bootstrap {
  return BootstrapSchema.parse(JSON.parse(text))
}

export function readBootstrap(doc: Document = document): Bootstrap {
  const el = doc.getElementById('agnes-bootstrap')
  if (!el?.textContent) throw new BootstrapMissingError()
  return parseBootstrap(el.textContent)
}
