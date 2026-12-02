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
  memory_review: z.object({ ready: z.number() }).nullable().optional(),
  setup: z
    .object({
      done: z.number(),
      remaining: z.number(),
      steps: z.array(
        z.object({ label: z.string(), href: z.string(), done: z.boolean(), failed: z.boolean() }),
      ),
    })
    .nullable()
    .optional(),
  journey: z
    .object({ steps: z.array(z.string()), done: z.number().nullable() })
    .nullable()
    .optional(),
  holders: z
    .array(
      z.object({
        label: z.string(),
        href: z.string(),
        icon: z.string(),
        match: z.array(z.string()),
      }),
    )
    .optional(),
  footer: z
    .object({ copyright: z.string().nullable(), privacy_url: z.string().nullable() })
    .optional(),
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

const FeatureOffSchema = z.object({
  name: z.string(),
  what: z.string(),
  setting_href: z.string().nullable(),
})

export const PageErrorSchema = z.object({
  code: z.number(),
  title: z.string(),
  explain: z.string(),
  tone: z.enum(['gone', 'locked', 'broken', 'wait']),
  reason: z
    .discriminatedUnion('kind', [
      z.object({
        kind: z.literal('not_shared'),
        object_kind: z.string(),
        name: z.string(),
        request_destination: z.enum(['url', 'webhook']).nullish(),
        request: z
          .object({
            id: z.string(),
            status: z.string(),
            destination: z.string(),
            tables: z.array(z.string()),
            requested_at: z.string().nullish(),
            decided_at: z.string().nullish(),
            receiver_request_id: z.string().nullish(),
            status_url: z.string().nullish(),
            decision_note: z.string().nullish(),
            form_url: z.string().nullish(),
          })
          .nullish(),
      }),
      z.object({ kind: z.literal('bridge'), href: z.string(), name: z.string() }),
      z.object({ kind: z.literal('view_as_self') }),
      z.object({ kind: z.literal('view_as'), target_email: z.string() }),
      z.object({ kind: z.literal('admin_elevation_paused') }),
      z.object({ kind: z.literal('artifact_unavailable'), share: z.string() }),
    ])
    .nullable(),
  request_id: z.string().nullable(),
  debug: z
    .object({ path: z.string(), message: z.string(), traceback: z.string().nullable() })
    .nullable(),
})

export const FlagsSchema = z.object({
  guards: z.record(z.string(), z.boolean()),
  not_found: z.array(z.string()),
  access: z.record(z.string(), z.boolean()),
  requires: z.record(z.string(), z.boolean()).optional(),
  off: z.record(z.string(), FeatureOffSchema).optional(),
  off_paths: z.record(z.string(), z.object({ name: z.string(), what: z.string() })).optional(),
})

export type Flags = z.infer<typeof FlagsSchema>
export type FeatureOffInfo = z.infer<typeof FeatureOffSchema>
export type PageError = z.infer<typeof PageErrorSchema>

export const BootstrapSchema = z.object({
  user: z.object({
    id: z.string().nullable(),
    email: z.string().nullable(),
    name: z.string().nullable(),
    is_admin: z.boolean(),
    can_chat: z.boolean().optional(),
    can_read_transcripts: z.boolean().optional(),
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
      chrome: z.enum(['admin', 'app', 'bare']).optional(),
      title: z.string().optional(),
      sheet: z.boolean().optional(),
      full_width: z.boolean().optional(),
      // On a parameterized entry only: the literal paths the server answers ahead of it.
      literal_siblings: z.array(z.string()).optional(),
      // Only on an entry that opted in (`"section_tabs": true` in
      // web/spa-routes.json) — resolved server-side for that entry's own path.
      section_tabs: z.array(SectionTabSchema).optional(),
      detail_back: z.object({ href: z.string(), label: z.string() }).optional(),
      stylesheets: z.array(z.string()).optional(),
      app_screen: z.boolean().optional(),
      guard: z.string().optional(),
      access: z.string().optional(),
      entity: z.string().optional(),
      redirect: z.string().optional(),
      requires: z.string().optional(),
    }),
  ),
  flags: FlagsSchema.optional(),
  version: z.string().optional(),
  chat_return: z.object({ href: z.string(), label: z.string() }).optional(),
  artifacts: z
    .object({
      web_editor: z.boolean().optional(),
      sheets: z.boolean().optional(),
      sheet_engine_version: z.string().nullish(),
      space_reader_enabled: z.boolean().optional(),
      confluence_import_enabled: z.boolean().optional(),
      editor_assistant: z
        .object({
          enabled: z.boolean(),
          configured: z.boolean(),
          max_document_chars: z.number().nullish(),
        })
        .optional(),
      edit_prompt: z.string().optional(),
      static_previews: z.boolean().optional(),
      public_links: z.boolean(),
      status_enabled: z.boolean().optional(),
      default_visibility: z.enum(['instance', 'public']),
      host: z.string().nullable(),
      origin: z.string().nullable().optional(),
      apps: z.boolean().optional(),
      viewer: z.boolean().optional(),
      metric_governance: z.boolean().optional(),
    })
    .optional(),
  password: z.object({ has_password: z.boolean() }).optional(),
  home: z
    .object({
      artifacts: z.boolean(),
      agents: z.boolean(),
      guided_add: z.boolean().optional(),
      monitored_indicators: z.boolean().optional(),
      focus: z.boolean().optional(),
    })
    .optional(),
  settings: z
    .object({
      memory: z.boolean(),
      watches: z.boolean(),
      personal_agent: z.boolean(),
      personal_agent_href: z.string(),
      inbox: z.boolean().optional(),
    })
    .optional(),
  memory_review: z
    .object({
      curator: z.boolean(),
      metric_owner: z.boolean(),
      decision_owner: z.boolean().optional(),
      topic_findings: z.boolean().optional(),
      curated_domain_ids: z.array(z.string()).optional(),
      team_hint: z.boolean().optional(),
      data_requests: z.boolean().optional(),
      curator_routing: z.boolean().optional(),
      business_owner_routing: z.boolean().optional(),
      question_decide: z.boolean().optional(),
      metric_notes: z.boolean().optional(),
      skill_proposals: z.boolean().optional(),
      skill_apply: z.boolean().optional(),
      questions: z.boolean().optional(),
    })
    .optional(),
  agent_conversations: z.boolean().optional(),
  framed: z.boolean().optional(),
  standing_instructions: z.boolean().optional(),
  news: z.boolean().optional(),
  graph: z.boolean().optional(),
  quiet_telemetry: z.boolean().optional(),
  telemetry_health: z.boolean().optional(),
  issue_triage: z.boolean().optional(),
  error: PageErrorSchema.optional(),
  web_journey_metrics: z.boolean().optional(),
  switches: z
    .object({
      plugins_destination: z.boolean(),
      artifact_viewer: z.boolean().optional(),
      knowledge: z.boolean().optional(),
      company_decisions: z.boolean().optional(),
      metric_governance: z.boolean().optional(),
      agent_data_app_access: z.boolean().optional(),
      data_app_viewer: z.boolean().optional(),
      semantic_source_vault_token: z.boolean().optional(),
      semantic_ossie_0_3: z.boolean().optional(),
      data_app_trash: z.boolean().optional(),
      named_browse_destinations: z.boolean().optional(),
      unsaved_changes_guard: z.boolean().optional(),
      copilot_conversation_prewarm: z.boolean().optional(),
      copilot_conversation_background_runs: z.boolean().optional(),
      admin_apps_status_marks: z.boolean().optional(),
      learned_check_results: z.boolean().optional(),
      watch_channel_edit: z.boolean().optional(),
      agent_first_prompts: z.boolean().optional(),
      simple_agents_list: z.boolean().optional(),
      agent_builder_retired: z.boolean().optional(),
      agent_topics: z.boolean().optional(),
      agent_chat_setup: z.boolean().optional(),
      agent_opens_ready: z.boolean().optional(),
      mcp_display_names: z.boolean().optional(),
      sharepoint_parent_scope_proposal: z.boolean().optional(),
      quick_search: z.boolean().optional(),
      person_initials_avatars: z.boolean().optional(),
      artifact_embeds: z.boolean().optional(),
      artifact_recently_opened: z.boolean().optional(),
      artifact_prepared_numbers: z.boolean().optional(),
      artifact_agnes_panel: z.boolean().optional(),
      artifact_space_reader: z.boolean().optional(),
      data_app_service_identity: z.boolean().optional(),
      owned_groups: z.boolean().optional(),
      unit_groups: z.boolean().optional(),
      synced_row_rules: z.boolean().optional(),
      sharepoint_site_registration: z.boolean().optional(),
      connect_page: z.boolean().optional(),
      diagram_full_screen: z.boolean().optional(),
      better_search: z.boolean().optional(),
    })
    .optional(),
  chat_pin_to_home: z.boolean().optional(),
  chat_media_upload: z.object({ accept: z.string(), hint: z.string() }).optional(),
  chat_stream_block_sealing: z.boolean().optional(),
  chat_merge_follow_ups: z.boolean().optional(),
  chat_quick_choices: z.boolean().optional(),
  chat_question_offers: z.boolean().optional(),
  chat_decision_offers: z.boolean().optional(),
  chat_message_max_chars: z.number().int().positive().optional(),
  voice: z.object({ available: z.boolean(), ready: z.boolean() }).optional(),
  user_memory: z
    .object({
      on: z.boolean(),
      notes: z.number(),
      agent_id: z.string().nullable(),
      auto_noted: z.array(z.object({ id: z.string(), content: z.string() })),
    })
    .optional(),
  not_found: z.boolean().optional(),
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
function tabSwitchedOff(bootstrap: Bootstrap, tab: SectionTab): boolean {
  const guards = bootstrap.flags?.guards
  if (!guards || tab.active) return false
  const guard = bootstrap.routes.find((r) => r.path === tab.href.split('?')[0])?.guard
  return guard !== undefined && guards[guard] === false
}

export function sectionTabsFor(bootstrap: Bootstrap, path: string): SectionTab[] {
  const tabs = routeEntryFor(bootstrap, path)?.section_tabs ?? []
  return tabs.filter((tab) => !tabSwitchedOff(bootstrap, tab))
}

export function detailBackFor(
  bootstrap: Bootstrap,
  path: string,
): { href: string; label: string } | undefined {
  return routeEntryFor(bootstrap, path)?.detail_back
}

export function routeEntryFor(bootstrap: Bootstrap, path: string) {
  const matching = (r: Bootstrap['routes'][number]) =>
    matchesTemplate(r.path, path) && !(r.literal_siblings ?? []).includes(path)
  return (
    bootstrap.routes.find((r) => r.path === path) ??
    bootstrap.routes.find((r) => matching(r) && !r.path.endsWith('/$')) ??
    bootstrap.routes.find(matching)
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

let guardsRead: { text: string; guards: Record<string, boolean> } | null = null

export function guardOn(name: string): boolean {
  if (typeof document === 'undefined') return true
  try {
    const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
    if (guardsRead?.text !== text)
      guardsRead = { text, guards: parseBootstrap(text).flags?.guards ?? {} }
    return guardsRead.guards[name] !== false
  } catch {
    return true
  }
}
