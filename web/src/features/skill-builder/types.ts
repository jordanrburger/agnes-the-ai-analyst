export type BuilderType = "skill" | "plugin" | "agent";

export const TYPE_ORDER: readonly BuilderType[] = ["skill", "plugin", "agent"];

export const isBuilderType = (value: unknown): value is BuilderType =>
  value === "skill" || value === "plugin" || value === "agent";

export interface TypeConfig {
  key: BuilderType;
  label: string;
  newTitle: string;
  source: "markdown" | "bundle";
  what: string;
  takes: string;
  blurb: string;
  bodyLabel: string;
  bodyNote: string;
  secTitle: string;
  secNote: string;
  secSub: string;
  bodyPlaceholder: string;
  descNote: string;
  descPlaceholder: string;
  descPreview: string;
  namePlaceholder: string;
  nameExample: string;
  checkLabel: string;
  checkTitle: string;
  convOpening: string;
  convPlaceholder: string;
  convStarters: readonly string[];
}

export const TYPES: Record<BuilderType, TypeConfig> = {
  skill: {
    key: "skill",
    label: "Skill",
    newTitle: "New skill",
    source: "markdown",
    what: "A step-by-step recipe an agent loads on demand — how to run a report, how to shape a query, how your team does a thing.",
    takes: "Markdown instructions",
    blurb:
      "A Skill is a recipe an agent loads when it needs one — how to run a report, how your team does a thing. You write it as Markdown.",
    bodyLabel: "Skill content",
    bodyNote: "Markdown",
    secTitle: "Instructions",
    secNote: "the skill body",
    secSub: "The step-by-step Markdown an agent follows once the skill loads.",
    bodyPlaceholder:
      "## Steps\n1. …\n2. …\n\nDescribe exactly what the agent should do, step by step.",
    descNote: "— the trigger",
    descPlaceholder:
      "Use when … (the situation that should make an agent load this skill).",
    descPreview:
      "Use when … (the trigger that tells an agent to load this skill).",
    namePlaceholder: "quarterly-report-recipe",
    nameExample: "quarterly-report-recipe",
    checkLabel: "Check",
    checkTitle: "Advisory check — doesn’t block publishing",
    convOpening:
      "Hi! Tell me what this skill should do and I will draft it — the recipe, when an agent should reach for it, and a name. For example, “how to pull last quarter’s revenue by region”.",
    convPlaceholder:
      "Tell me what this skill should do — or attach a file to draft from…",
    convStarters: [
      "A recipe for our weekly revenue report",
      "How to check a pipeline is healthy",
      "Our house rules for writing SQL",
    ],
  },
  plugin: {
    key: "plugin",
    label: "Plugin",
    newTitle: "New plugin",
    source: "bundle",
    what: "One install that hands someone several things at once — skills and agent templates you pick from the Library, or a bundle with commands, hooks and MCP servers packaged elsewhere.",
    takes: "Items from the Library, or a .zip",
    blurb:
      "A Plugin hands someone several things at once: {items}, or a .zip packaged elsewhere.",
    bodyLabel: "Contents",
    bodyNote: "",
    secTitle: "Contents",
    secNote: "what it carries",
    secSub:
      "Pick what this plugin installs. Anything in the Library can go in; a packaged .zip works too.",
    bodyPlaceholder: "",
    descNote: "— what it does",
    descPlaceholder: "What the plugin adds and who should install it.",
    descPreview: "What the plugin adds and who should install it.",
    namePlaceholder: "my-team-toolkit",
    nameExample: "my-team-toolkit",
    checkLabel: "Check bundle",
    checkTitle: "Bundle contents — advisory",
    convOpening:
      "Hi! A plugin is one install that hands someone several things at once. Pick what it should carry on the right — skills and agent templates already in the Library — or upload a packaged .zip. Worth knowing: a skill you save here already ships on its own, so a plugin is only for bundling several together.",
    convPlaceholder:
      "Tell me what this plugin does — or attach a file to draft from…",
    convStarters: [
      "It adds Jira commands",
      "Describe it for someone who has not used it",
      "Suggest a category",
    ],
  },
  agent: {
    key: "agent",
    label: "Agent Template",
    newTitle: "New agent template",
    source: "markdown",
    what: "A starting point other people build their own agent from — a named role with its own brief, shared through the Library. Behavior only: the person who uses it brings their own data.",
    takes: "Markdown role definition",
    blurb:
      "An Agent Template is a starting point others build their own agent from. Behavior only — whoever uses it brings their own data, so nothing you write here inherits yours.",
    bodyLabel: "Role definition",
    bodyNote: "Markdown",
    secTitle: "Role & instructions",
    secNote: "the template body",
    secSub:
      "Who this agent is, what it is for, and how it should work. This is what someone starts from when they build an agent out of your template.",
    bodyPlaceholder: "You are …\n\n## What you do\n- …\n\n## How you work\n- …",
    descNote: "— what it does, and when to use it",
    descPlaceholder:
      "What the agent does. Use for … (the situation that calls for it).",
    descPreview:
      "What the agent does. Use for … (the situation that calls for it).",
    namePlaceholder: "release-notes-writer",
    nameExample: "release-notes-writer",
    checkLabel: "Check",
    checkTitle: "Advisory check — doesn’t block publishing",
    convOpening:
      "Hi! Describe the role this template should give an agent — who it is, what it does, what it should refuse — and I will draft the brief. Remember it carries no data access of its own.",
    convPlaceholder:
      "Describe the role this template gives — or attach a file to draft from…",
    convStarters: [
      "A careful finance analyst",
      "Someone who triages support tickets",
      "A reviewer that never guesses a number",
    ],
  },
};

export interface Home {
  href: string;
  label: string;
}

export function homeFor(named: boolean, pluginsNext: boolean): Home {
  if (named) return { href: "/marketplace", label: "Marketplace" };
  if (pluginsNext) return { href: "/plugins", label: "Plugins" };
  return { href: "/library", label: "Library" };
}

export const NO_REVIEW_LEAD = 'Automated review is not available on this instance.'
export const NO_REVIEW_BODY =
  'You can publish, but your submission stays hidden from everyone until an administrator runs the review manually.'
export const NO_REVIEW_TEXT = `${NO_REVIEW_LEAD} ${NO_REVIEW_BODY}`
