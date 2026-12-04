import { Button, Card, Modal, Tooltip } from '@keboola/design'
import { ArrowRight, Check, Copy, Info } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState, type CSSProperties, type ReactNode } from 'react'
import { AppLink, ChoiceList, KindGlyph, KindTile } from '../../patterns'
import { T } from './styles'
import type { FiltersApi } from './api'
import { NewArtifactButton } from './Menus'
import { MakeScene, useTyped, type SceneKey } from './MakeScenes'
import { useDialogOpenerFocus } from '../../patterns/DialogShell'
import { useLookNext } from '../../patterns/look'
import { copyText } from '../../patterns/useCopy'
import { useBrand } from '../../brand'

export type ExampleKey = SceneKey

export type ExampleKind = 'page' | 'app'

export interface ArtifactExample {
  key: ExampleKey
  kind: ExampleKind
  title: string
  story: string
  prompt: string
  docs: string
  docsLabel: string
  showsGuide: boolean
}

export interface ArtifactsGuide {
  id: string
  title: string
}

export interface ArtifactExamplesProps {
  narrow?: boolean
  apps?: boolean
  guide?: ArtifactsGuide | null
  onGuideNeeded?: () => void
  note?: string
  origin?: string | null
}

export const ARTIFACTS_GUIDE_KEYWORD = 'artifacts-guide'
export const LIBRARY_PATH = '/library'

const DOCS = '/marketplace/curated/agnes-builtin/artifact-publisher/skill/'
const APP_DOCS = '/marketplace/curated/agnes-builtin/data-app-builder/skill/agnes-data-apps-extras'

export const madeHere = (brand: string) => `Ask ${brand} for a page to read or an app to use.`
const PAGES_ONLY =
  'One stable link, every version kept, shared with exactly the people who should read it.'

export const ARTIFACT_EXAMPLES: readonly ArtifactExample[] = [
  {
    key: 'report',
    kind: 'page',
    title: 'Report',
    story: 'Research, written up to share',
    prompt:
      'Turn my research on <topic> into a report page with a short summary, and share it with <group>.',
    docs: DOCS + 'artifact-publisher',
    docsLabel: 'Publishing pages',
    showsGuide: false,
  },
  {
    key: 'deck',
    kind: 'page',
    title: 'Deck',
    story: 'Notes you present from',
    prompt: 'Make a deck from my notes for <meeting>: key numbers first, one idea per slide.',
    docs: DOCS + 'artifact-publisher',
    docsLabel: 'Presenting a page',
    showsGuide: false,
  },
  {
    key: 'living',
    kind: 'page',
    title: 'Living page',
    story: 'Grows version by version',
    prompt:
      'Start a living page for feedback on <feature>. Publish each new round as a version and tell me what changed.',
    docs: DOCS + 'artifact-collaboration',
    docsLabel: 'Versions and comments',
    showsGuide: false,
  },
  {
    key: 'dashboard',
    kind: 'page',
    title: 'Live dashboard',
    story: 'Numbers that keep updating',
    prompt:
      'Build a dashboard page of <metric> by <dimension> that refreshes from our data, and share it with <group>.',
    docs: DOCS + 'artifact-live-data',
    docsLabel: 'Live data',
    showsGuide: true,
  },
  {
    key: 'tool',
    kind: 'app',
    title: 'Team tool',
    story: 'Filters and drill-downs',
    prompt: 'Build an app where <team> can filter <data> by <field> and open any row for detail.',
    docs: APP_DOCS,
    docsLabel: 'Building apps',
    showsGuide: false,
  },
  {
    key: 'form',
    kind: 'app',
    title: 'Form',
    story: 'Answers saved to a table',
    prompt: 'Build a form that collects <answers> from <group> and saves each one to a table.',
    docs: APP_DOCS,
    docsLabel: 'Building apps',
    showsGuide: false,
  },
]

export function useArtifactsGuide(api: FiltersApi, enabled = true): ArtifactsGuide | null {
  const { data } = useQuery({
    queryKey: ['artifacts-filters', 'examples-guide'] as const,
    queryFn: () => api.list({ view: 'all', keyword: ARTIFACTS_GUIDE_KEYWORD, limit: 1 }),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  })
  const row = data?.data[0]
  return row ? { id: row.id, title: row.title || 'Walkthrough' } : null
}

function ExampleIcon({ example, size }: { example: ArtifactExample; size: 32 | 40 }) {
  return (
    <span data-example-icon={example.key} className="tw:inline-flex">
      <KindTile kind={example.kind} size={size} />
    </span>
  )
}

export function examplesFor(apps: boolean): readonly ArtifactExample[] {
  return apps ? ARTIFACT_EXAMPLES : ARTIFACT_EXAMPLES.filter((example) => example.kind === 'page')
}

function TryButton({
  example,
  onTry,
}: {
  example: ArtifactExample
  onTry: (e: ArtifactExample) => void
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      aria-label={`Try it: ${example.title}`}
      onClick={() => onTry(example)}
    >
      Try it
    </Button>
  )
}

function FullCard({
  example,
  onTry,
}: {
  example: ArtifactExample
  onTry: (e: ArtifactExample) => void
}) {
  return (
    <li className="tw:flex tw:min-w-0">
      <Card bordered padding="medium" className="tw:flex tw:w-full tw:flex-col tw:gap-2">
        <ExampleIcon example={example} size={40} />
        <h3 className="tw:mt-1 tw:text-base tw:font-semibold" style={{ color: T.text, margin: 0 }}>
          {example.title}
        </h3>
        <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          {example.story}
        </p>
        <div className="tw:mt-auto tw:pt-1">
          <TryButton example={example} onTry={onTry} />
        </div>
      </Card>
    </li>
  )
}

function gridStyle(narrow: boolean, min: number): CSSProperties {
  return {
    listStyle: 'none',
    margin: 0,
    padding: 0,
    gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : `repeat(auto-fill, minmax(${min}px, 1fr))`,
  }
}

function HeroArt() {
  return (
    <svg viewBox="0 0 240 180" fill="none" aria-hidden width="100%" className="tw:block">
      <rect
        x="70"
        y="20"
        width="120"
        height="148"
        rx="10"
        fill={T.primaryLight}
        stroke={T.border}
        strokeWidth={1.5}
      />
      <rect
        x="58"
        y="28"
        width="120"
        height="148"
        rx="10"
        fill={T.surfaceDim}
        stroke={T.border}
        strokeWidth={1.5}
      />
      <rect
        x="46"
        y="36"
        width="120"
        height="136"
        rx="10"
        fill={T.surface}
        stroke={T.border}
        strokeWidth={1.5}
      />
      <rect x="62" y="54" width="62" height="8" rx="4" fill={T.textSecondary} />
      <rect x="62" y="72" width="88" height="5" rx="2.5" fill={T.border} />
      <rect x="62" y="83" width="78" height="5" rx="2.5" fill={T.border} />
      <rect x="62" y="100" width="88" height="48" rx="6" fill={T.surfaceDim} />
      <path
        d="M70 138l16-14 14 8 16-18 16 10 12-12"
        stroke={T.primary}
        strokeWidth={2.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <rect x="150" y="12" width="44" height="22" rx="11" fill={T.primary} />
      <text x="172" y="27" textAnchor="middle" fill={T.surface} fontSize={12} fontWeight={700}>
        v3
      </text>
      <circle cx="188" cy="118" r="17" fill="var(--ds-assistant-soft)" />
      <path
        d="M181 118h14M184 112l-3 6 3 6M192 112l3 6-3 6"
        stroke="var(--ds-assistant-ink)"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function displayOrigin(origin: string) {
  return origin.replace(/^https:\/\//, '')
}

function Hero({
  narrow,
  origin,
  apps,
}: {
  narrow: boolean
  origin?: string | null
  apps: boolean
}) {
  const brand = useBrand()
  return (
    <Card
      bordered
      padding="large"
      className="tw:grid tw:items-center tw:gap-6"
      style={{ gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(0, 1fr) 220px' }}
    >
      <div className="tw:min-w-0">
        <p
          className="tw:mb-2 tw:text-xs tw:font-bold tw:uppercase"
          style={{ color: T.primary, letterSpacing: '0.06em', marginTop: 0 }}
        >
          What you make here
        </p>
        <h2
          id="artifact-examples-title"
          className={narrow ? 'tw:text-xl tw:font-bold' : 'tw:text-2xl tw:font-bold'}
          style={{ color: T.text, margin: '0 0 10px', maxWidth: '30ch', lineHeight: 1.25 }}
        >
          {apps
            ? 'Turn what you and your assistant make into a page people read or an app they use.'
            : 'Turn what you and your assistant make into a page people can open, trust and build on.'}
        </h2>
        <p
          className="tw:text-sm"
          style={{ color: T.textSecondary, margin: '0 0 18px', maxWidth: '60ch', lineHeight: 1.55 }}
        >
          {apps
            ? madeHere(brand.full)
            : 'One stable link, every version kept, shared with exactly the people who should read it, and readable by their assistants too.'}
        </p>
        <div className="tw:mb-3 tw:flex tw:flex-wrap tw:gap-2">
          <NewArtifactButton />
          <Button asChild variant="secondary" size="small">
            <AppLink href={LIBRARY_PATH}>Get the Artifacts skills</AppLink>
          </Button>
        </div>
        <p
          className="tw:text-xs"
          style={{ color: T.textMuted, margin: 0, maxWidth: '64ch', lineHeight: 1.5 }}
        >
          Your assistant already knows how: the Artifacts skills and the Artifacts assistant are in
          everyone's Library.
          {origin && (
            <>
              {' '}
              Other agents can read the same know-how at{' '}
              <AppLink
                href={`${origin}/skill`}
                rel="noopener"
                style={{ color: T.link, overflowWrap: 'anywhere' }}
              >
                {displayOrigin(origin)}/skill
              </AppLink>
              .
            </>
          )}
        </p>
      </div>
      {!narrow && <HeroArt />}
    </Card>
  )
}

function TryDialog({
  example,
  guide,
  onClose,
}: {
  example: ArtifactExample | null
  guide?: ArtifactsGuide | null
  onClose: () => void
}) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [shownFor, setShownFor] = useState<ArtifactExample | null>(example)
  if (shownFor !== example) {
    setShownFor(example)
    setCopyState('idle')
  }
  const copy = () => {
    if (!example) return
    void copyText(example.prompt, { copied: null, failed: null }).then((copied) =>
      setCopyState(copied ? 'copied' : 'failed'),
    )
  }
  const walkthrough = example?.showsGuide ? guide : null
  const dialogFocus = useDialogOpenerFocus()
  return (
    <Modal open={example !== null} onOpenChange={(next) => !next && onClose()}>
      {example && (
        <Modal.Content size="medium" {...dialogFocus}>
          <Modal.Header description={example.story}>{example.title}</Modal.Header>
          <Modal.Body className="tw:flex tw:flex-col tw:gap-3">
            <p
              id="artifact-example-prompt-label"
              className="tw:text-sm tw:font-semibold"
              style={{ color: T.textSecondary, margin: 0 }}
            >
              Paste this into your assistant, then fill in the parts in angle brackets.
            </p>
            <pre
              aria-labelledby="artifact-example-prompt-label"
              tabIndex={0}
              className="tw:rounded-md tw:px-3 tw:py-3 tw:font-mono tw:text-sm"
              style={{
                margin: 0,
                maxHeight: '40vh',
                overflow: 'auto',
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
                lineHeight: 1.55,
                color: T.text,
                background: T.surfaceDim,
              }}
            >
              {example.prompt}
            </pre>
            <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
              <AppLink href={example.docs} external style={{ color: T.link }}>
                Guide: {example.docsLabel}
              </AppLink>
              {walkthrough && (
                <>
                  {' '}
                  <span aria-hidden>·</span>{' '}
                  <AppLink
                    href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}
                    style={{ color: T.link }}
                  >
                    Walkthrough: {walkthrough.title}
                  </AppLink>
                </>
              )}
            </p>
            <span className="tw:sr-only" aria-live="polite">
              {copyState === 'copied' ? 'Prompt copied' : ''}
            </span>
          </Modal.Body>
          <Modal.Footer>
            <Button type="button" variant="invisible" onClick={onClose}>
              Close
            </Button>
            <Button type="button" variant="primary" onClick={copy}>
              {copyState === 'copied'
                ? 'Copied'
                : copyState === 'failed'
                  ? 'Select and copy the text'
                  : 'Copy prompt'}
            </Button>
          </Modal.Footer>
        </Modal.Content>
      )}
    </Modal>
  )
}

export function ArtifactExamples(props: ArtifactExamplesProps) {
  return useLookNext() ? (
    <NextArtifactExamples {...props} />
  ) : (
    <ClassicArtifactExamples {...props} />
  )
}

function NextArtifactExamples({
  narrow = false,
  apps = false,
  guide,
  onGuideNeeded,
  note,
  origin,
}: ArtifactExamplesProps) {
  const [trying, setTrying] = useState<ArtifactExample | null>(null)
  const tryExample = (example: ArtifactExample) => {
    setTrying(example)
    if (example.showsGuide) onGuideNeeded?.()
  }
  return (
    <section
      aria-labelledby="artifact-examples-title"
      data-artifact-examples="full"
      className="tw:flex tw:flex-col tw:gap-4"
    >
      {note && (
        <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
          {note}
        </p>
      )}
      <Hero narrow={narrow} origin={origin} apps={apps} />
      <ul className="tw:grid tw:gap-3" style={gridStyle(narrow, 260)}>
        {examplesFor(apps).map((example) => (
          <FullCard key={example.key} example={example} onTry={tryExample} />
        ))}
      </ul>
      <TryDialog example={trying} guide={guide} onClose={() => setTrying(null)} />
    </section>
  )
}

function TypedPrompt({ prompt }: { prompt: string }) {
  const plain = prompt.replace(/[<>]/g, '')
  const typed = useTyped(plain)
  const parts: { text: string; slot: boolean }[] = []
  let left = typed
  for (const part of prompt.split(/(<[^>]+>)/)) {
    if (left <= 0 || part === '') continue
    const slot = /^<[^>]+>$/.test(part)
    const text = slot ? part.slice(1, -1) : part
    parts.push({ text: text.slice(0, left), slot })
    left -= text.length
  }
  return (
    <>
      <span className="tw:sr-only">{plain}</span>
      <span aria-hidden>
        {parts.map((part, index) =>
          part.slot ? (
            <span key={index} className="make-ask__slot">
              {part.text}
            </span>
          ) : (
            <span key={index}>{part.text}</span>
          ),
        )}
        {typed < plain.length && <span className="make-ask__caret" />}
      </span>
    </>
  )
}

export function chatHref(prompt: string): string {
  return `/chat?q=${encodeURIComponent(prompt)}`
}

interface ArtifactExamplesButtonProps {
  narrow?: boolean
  apps?: boolean
  guide?: ArtifactsGuide | null
  onGuideNeeded?: () => void
  origin?: string | null
}

export function ArtifactExamplesButton(props: ArtifactExamplesButtonProps) {
  return useLookNext() ? (
    <NextArtifactExamplesButton {...props} />
  ) : (
    <ClassicArtifactExamplesButton {...props} />
  )
}

function NextArtifactExamplesButton({
  narrow = false,
  apps = false,
  guide,
  onGuideNeeded,
}: ArtifactExamplesButtonProps) {
  const brand = useBrand()
  const examples = examplesFor(apps)
  const title = apps ? 'What can you make here?' : 'What can artifacts do?'
  const [open, setOpen] = useState(false)
  const [pickedKey, setPickedKey] = useState<ExampleKey>(examples[0]!.key)
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const picked = examples.find((e) => e.key === pickedKey) ?? examples[0]!
  const pick = (key: ExampleKey) => {
    setPickedKey(key)
    setCopyState('idle')
    if (examples.find((example) => example.key === key)?.showsGuide) onGuideNeeded?.()
  }
  const copy = () => {
    void copyText(picked.prompt, { copied: null, failed: null }).then((copied) =>
      setCopyState(copied ? 'copied' : 'failed'),
    )
  }
  const walkthrough = picked.showsGuide ? guide : null
  const stage = (
    <section
      aria-label={`Example: ${picked.title}`}
      className={`make-stage make-stage--${picked.kind}`}
    >
      <span className="make-stage__tag">
        <KindGlyph kind={picked.kind} size={14} />
        {picked.kind === 'page' ? 'A page people read' : 'An app people use'}
      </span>
      <div className="make-stage__view">
        <MakeScene key={picked.key} scene={picked.key} />
      </div>
      <div className="make-ask">
        <p className="make-ask__prompt" aria-label={`Prompt: ${picked.title}`} tabIndex={0}>
          <TypedPrompt key={picked.key} prompt={picked.prompt} />
        </p>
        <div className="make-ask__row">
          <span className="make-ask__hint">
            {walkthrough ? (
              <AppLink href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}>
                Walkthrough: {walkthrough.title}
              </AppLink>
            ) : copyState === 'failed' ? (
              'Select the prompt to copy it'
            ) : (
              'Fill in the highlighted parts in chat'
            )}
          </span>
          <span className="make-ask__acts">
            <Tooltip tooltip={copyState === 'copied' ? 'Copied' : 'Copy prompt'} triggerAsChild>
              <Button
                type="button"
                variant="invisible"
                size="icon-sm"
                aria-label="Copy prompt"
                onClick={copy}
              >
                {copyState === 'copied' ? (
                  <Check aria-hidden size={16} />
                ) : (
                  <Copy aria-hidden size={16} />
                )}
              </Button>
            </Tooltip>
            <Button
              type="button"
              variant="primary"
              size="small"
              onClick={() => window.location.assign(chatHref(picked.prompt))}
            >
              Ask {brand.full}
              <ArrowRight aria-hidden size={14} />
            </Button>
          </span>
        </div>
        <span className="tw:sr-only" aria-live="polite">
          {copyState === 'copied' ? 'Prompt copied' : ''}
        </span>
      </div>
    </section>
  )
  return (
    <>
      <Tooltip tooltip={title} triggerAsChild>
        <Button
          type="button"
          variant="invisible"
          size="icon-xs"
          aria-label={title}
          onClick={() => {
            pick(examples[0]!.key)
            setOpen(true)
          }}
        >
          <Info aria-hidden size={18} />
        </Button>
      </Tooltip>
      <Modal open={open} onOpenChange={setOpen}>
        <Modal.Content size="large" data-artifact-examples="modal">
          <Modal.Header description={apps ? madeHere(brand.full) : PAGES_ONLY}>
            {title}
          </Modal.Header>
          <Modal.Body>
            <div className="make-guide">
              <div className="make-guide__side">
                <ChoiceList<ExampleKey>
                  label={title}
                  value={picked.key}
                  onChange={pick}
                  describe="always"
                  followHover={!narrow}
                  items={examples.map((example) => ({
                    value: example.key,
                    title: example.title,
                    description: example.story,
                    leading: <ExampleIcon example={example} size={32} />,
                    group: apps ? (example.kind === 'page' ? 'Artifacts' : 'Apps') : undefined,
                    detail: narrow ? stage : undefined,
                  }))}
                />
                <p className="make-guide__how">
                  <AppLink href={picked.docs} external>
                    How it works: {picked.docsLabel}
                  </AppLink>
                </p>
              </div>
              {!narrow && stage}
            </div>
          </Modal.Body>
        </Modal.Content>
      </Modal>
    </>
  )
}

type ClassicExampleKey = 'research' | 'meeting' | 'product' | 'team' | 'live' | 'watch'

interface ClassicExample {
  key: ClassicExampleKey
  title: string
  story: string
  prompt: string
  docs: string
  docsLabel: string
  showsGuide: boolean
}

interface ClassicArtifactExamplesProps {
  narrow?: boolean
  guide?: ArtifactsGuide | null
  onGuideNeeded?: () => void
  note?: string
  origin?: string | null
}

const classicExamples = (brand: string): readonly ClassicExample[] => [
  {
    key: 'research',
    title: 'Research your agent presents to you',
    story:
      'Your assistant turns a deep research into a readable, versioned report, with a summary and keywords you can search later.',
    prompt:
      'Using the artifact-publisher skill, publish my research on <topic> as an artifact: a readable report with a one-to-two sentence summary and a few keywords. Share it with <group> and send me the link.',
    docs: DOCS + 'artifact-publisher',
    docsLabel: 'Publishing artifacts (skill)',
    showsGuide: false,
  },
  {
    key: 'meeting',
    title: 'Meeting prep that becomes the deck',
    story:
      'Notes and numbers you present from, shared with the attendees before the meeting. The same link on the screen and in their inbox.',
    prompt:
      'Using the artifact-publisher skill, turn my notes for <meeting> into an artifact I can present from: the key numbers up front and one idea per section. Share it with <attendees group> and give me the link.',
    docs: DOCS + 'artifact-publisher',
    docsLabel: 'Publishing and sharing (skill)',
    showsGuide: false,
  },
  {
    key: 'product',
    title: 'Product research across its lifecycle',
    story:
      'One living document collecting customer feedback. Every round is a new version, every version is kept, and the diff shows what changed.',
    prompt:
      "Using the artifact-publisher skill, start a living product-research artifact for <product or feature> and publish today's customer feedback as version 1 with a summary. Each time I bring new feedback, publish a new version and tell me what changed since the last one.",
    docs: DOCS + 'artifact-publisher',
    docsLabel: 'Versions and review (skill)',
    showsGuide: false,
  },
  {
    key: 'team',
    title: 'A shared space for a team and its agents',
    story:
      "Colleagues' assistants read it and leave comments. You and your assistant fold them into the next version and mark each one addressed.",
    prompt:
      'Using the artifact-collaboration skill, go through the open comments on my artifact <link>, draft the next version that incorporates them and show me the changes. Once I approve, publish it and mark each comment addressed in that version.',
    docs: DOCS + 'artifact-collaboration',
    docsLabel: 'Collaboration and comments (skill)',
    showsGuide: false,
  },
  {
    key: 'live',
    title: `A live app on ${brand} data`,
    story:
      'A dashboard that refreshes from the catalog: the same numbers for a whole team, or each reader their own.',
    prompt:
      'Using the artifact-live-data skill, build an artifact dashboard of <metric> by <dimension> from the catalog. Use shared mode so the whole team sees the same numbers (or viewer mode so each reader sees only their own) and share it with <group>.',
    docs: DOCS + 'artifact-live-data',
    docsLabel: 'Live data (skill)',
    showsGuide: true,
  },
  {
    key: 'watch',
    title: 'Watch a policy and let an agent react',
    story:
      'Subscribe your agent to changes, for example to the travel policy, and get told what changed for you.',
    prompt:
      'Using the artifact-publisher skill, watch the artifact <link to the travel policy> for new versions. Whenever it changes, read the diff against the version I last saw and tell me in two or three sentences what changed for me.',
    docs: DOCS + 'artifact-collaboration',
    docsLabel: 'Watching and collaboration (skill)',
    showsGuide: true,
  },
]

const CLASSIC_TINT: Record<ClassicExampleKey, { ink: string; soft: string }> = {
  research: { ink: 'var(--ds-kind-library)', soft: 'var(--ds-kind-library-soft)' },
  meeting: { ink: 'var(--ds-kind-memory)', soft: 'var(--ds-kind-memory-soft)' },
  product: { ink: 'var(--ds-kind-recipe)', soft: 'var(--ds-kind-recipe-soft)' },
  team: { ink: 'var(--ds-kind-agent)', soft: 'var(--ds-kind-agent-soft)' },
  live: { ink: 'var(--ds-kind-app)', soft: 'var(--ds-kind-app-soft)' },
  watch: { ink: 'var(--ds-assistant-ink)', soft: 'var(--ds-assistant-soft)' },
}

const CLASSIC_GLYPH: Record<ClassicExampleKey, ReactNode> = {
  research: (
    <>
      <path d="M7 3h7l4 4v14H7z" />
      <path d="M14 3v4h4" />
      <circle cx="11.5" cy="13" r="2.6" />
      <path d="m13.4 14.9 2.1 2.1" />
    </>
  ),
  meeting: (
    <>
      <rect x="3" y="4" width="18" height="12" rx="1.5" />
      <path d="M12 16v4M8 20h8" />
      <path d="M7 12l3-3 2.5 2L17 8" />
    </>
  ),
  product: (
    <>
      <path d="M5 7h10v12H5z" />
      <path d="M8 4h11v12" />
      <path d="M8 11h4M8 14h4" />
    </>
  ),
  team: (
    <>
      <circle cx="8" cy="9" r="3" />
      <path d="M3 19c.6-3 2.6-4.5 5-4.5s4.4 1.5 5 4.5" />
      <rect x="14" y="5" width="7" height="6" rx="1.5" />
      <path d="M16.5 11v2l2-2" />
    </>
  ),
  live: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M7 16v-4M11 16V9M15 16v-6M19 16v-2" />
      <circle cx="18" cy="7" r="1" fill="currentColor" />
    </>
  ),
  watch: (
    <>
      <path d="M6 16V11a6 6 0 1 1 12 0v5l1.5 2h-15z" />
      <path d="M10 20.5a2 2 0 0 0 4 0" />
    </>
  ),
}

function ClassicExampleIcon({ example, size }: { example: ClassicExampleKey; size: 32 | 40 }) {
  const style: CSSProperties = {
    display: 'inline-grid',
    placeItems: 'center',
    flexShrink: 0,
    width: size,
    height: size,
    borderRadius: size === 40 ? 11 : 9,
    color: CLASSIC_TINT[example].ink,
    background: CLASSIC_TINT[example].soft,
  }
  const glyph = size === 40 ? 22 : 18
  return (
    <span aria-hidden data-example-icon={example} style={style}>
      <svg
        viewBox="0 0 24 24"
        width={glyph}
        height={glyph}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.7}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        {CLASSIC_GLYPH[example]}
      </svg>
    </span>
  )
}

function ClassicTryButton({
  example,
  onTry,
}: {
  example: ClassicExample
  onTry: (e: ClassicExample) => void
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      aria-label={`Try it: ${example.title}`}
      onClick={() => onTry(example)}
    >
      Try it
    </Button>
  )
}

function ClassicFullCard({
  example,
  onTry,
}: {
  example: ClassicExample
  onTry: (e: ClassicExample) => void
}) {
  return (
    <li className="tw:flex tw:min-w-0">
      <Card bordered padding="medium" className="tw:flex tw:w-full tw:flex-col tw:gap-2">
        <ClassicExampleIcon example={example.key} size={40} />
        <h3 className="tw:mt-1 tw:text-base tw:font-semibold" style={{ color: T.text, margin: 0 }}>
          {example.title}
        </h3>
        <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          {example.story}
        </p>
        <div className="tw:mt-auto tw:pt-1">
          <ClassicTryButton example={example} onTry={onTry} />
        </div>
      </Card>
    </li>
  )
}

function ClassicHero({ narrow, origin }: { narrow: boolean; origin?: string | null }) {
  return (
    <Card
      bordered
      padding="large"
      className="tw:grid tw:items-center tw:gap-6"
      style={{ gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(0, 1fr) 220px' }}
    >
      <div className="tw:min-w-0">
        <p
          className="tw:mb-2 tw:text-xs tw:font-bold tw:uppercase"
          style={{ color: T.primary, letterSpacing: '0.06em', marginTop: 0 }}
        >
          What artifacts are for
        </p>
        <h2
          id="artifact-examples-title"
          className={narrow ? 'tw:text-xl tw:font-bold' : 'tw:text-2xl tw:font-bold'}
          style={{ color: T.text, margin: '0 0 10px', maxWidth: '30ch', lineHeight: 1.25 }}
        >
          Turn what you and your assistant make into a document people can open, trust and build on.
        </h2>
        <p
          className="tw:text-sm"
          style={{ color: T.textSecondary, margin: '0 0 18px', maxWidth: '60ch', lineHeight: 1.55 }}
        >
          One stable link, every version kept, shared with exactly the people who should read it,
          and readable by their assistants too.
        </p>
        <div className="tw:mb-3 tw:flex tw:flex-wrap tw:gap-2">
          <NewArtifactButton />
          <Button asChild variant="secondary" size="small">
            <AppLink href={LIBRARY_PATH}>Get the Artifacts skills</AppLink>
          </Button>
        </div>
        <p
          className="tw:text-xs"
          style={{ color: T.textMuted, margin: 0, maxWidth: '64ch', lineHeight: 1.5 }}
        >
          Your assistant already knows how: the Artifacts skills and the Artifacts assistant are in
          everyone's Library.
          {origin && (
            <>
              {' '}
              Other agents can read the same know-how at{' '}
              <AppLink
                href={`${origin}/skill`}
                rel="noopener"
                style={{ color: T.link, overflowWrap: 'anywhere' }}
              >
                {displayOrigin(origin)}/skill
              </AppLink>
              .
            </>
          )}
        </p>
      </div>
      {!narrow && <HeroArt />}
    </Card>
  )
}

function ClassicTryDialog({
  example,
  guide,
  onClose,
}: {
  example: ClassicExample | null
  guide?: ArtifactsGuide | null
  onClose: () => void
}) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [shownFor, setShownFor] = useState<ClassicExample | null>(example)
  if (shownFor !== example) {
    setShownFor(example)
    setCopyState('idle')
  }
  const copy = () => {
    if (!example) return
    void copyText(example.prompt, { copied: null, failed: null }).then((copied) =>
      setCopyState(copied ? 'copied' : 'failed'),
    )
  }
  const walkthrough = example?.showsGuide ? guide : null
  const dialogFocus = useDialogOpenerFocus()
  return (
    <Modal open={example !== null} onOpenChange={(next) => !next && onClose()}>
      {example && (
        <Modal.Content size="medium" {...dialogFocus}>
          <Modal.Header description={example.story}>{example.title}</Modal.Header>
          <Modal.Body className="tw:flex tw:flex-col tw:gap-3">
            <p
              id="artifact-example-prompt-label"
              className="tw:text-sm tw:font-semibold"
              style={{ color: T.textSecondary, margin: 0 }}
            >
              Paste this into your assistant, then fill in the parts in angle brackets.
            </p>
            <pre
              aria-labelledby="artifact-example-prompt-label"
              tabIndex={0}
              className="tw:rounded-md tw:px-3 tw:py-3 tw:font-mono tw:text-sm"
              style={{
                margin: 0,
                maxHeight: '40vh',
                overflow: 'auto',
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
                lineHeight: 1.55,
                color: T.text,
                background: T.surfaceDim,
              }}
            >
              {example.prompt}
            </pre>
            <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
              <AppLink href={example.docs} external style={{ color: T.link }}>
                Guide: {example.docsLabel}
              </AppLink>
              {walkthrough && (
                <>
                  {' '}
                  <span aria-hidden>·</span>{' '}
                  <AppLink
                    href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}
                    style={{ color: T.link }}
                  >
                    Walkthrough: {walkthrough.title}
                  </AppLink>
                </>
              )}
            </p>
            <span className="tw:sr-only" aria-live="polite">
              {copyState === 'copied' ? 'Prompt copied' : ''}
            </span>
          </Modal.Body>
          <Modal.Footer>
            <Button type="button" variant="invisible" onClick={onClose}>
              Close
            </Button>
            <Button type="button" variant="primary" onClick={copy}>
              {copyState === 'copied'
                ? 'Copied'
                : copyState === 'failed'
                  ? 'Select and copy the text'
                  : 'Copy prompt'}
            </Button>
          </Modal.Footer>
        </Modal.Content>
      )}
    </Modal>
  )
}

export function ClassicArtifactExamples({
  narrow = false,
  guide,
  onGuideNeeded,
  note,
  origin,
}: ClassicArtifactExamplesProps) {
  const examples = classicExamples(useBrand().full)
  const [trying, setTrying] = useState<ClassicExample | null>(null)
  const tryExample = (example: ClassicExample) => {
    setTrying(example)
    if (example.showsGuide) onGuideNeeded?.()
  }
  return (
    <section
      aria-labelledby="artifact-examples-title"
      data-artifact-examples="full"
      className="tw:flex tw:flex-col tw:gap-4"
    >
      {note && (
        <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
          {note}
        </p>
      )}
      <ClassicHero narrow={narrow} origin={origin} />
      <ul className="tw:grid tw:gap-3" style={gridStyle(narrow, 260)}>
        {examples.map((example) => (
          <ClassicFullCard key={example.key} example={example} onTry={tryExample} />
        ))}
      </ul>
      <ClassicTryDialog example={trying} guide={guide} onClose={() => setTrying(null)} />
    </section>
  )
}

function ClassicPromptText({ prompt }: { prompt: string }) {
  return (
    <>
      {prompt.split(/(<[^>]+>)/).map((part, i) =>
        /^<[^>]+>$/.test(part) ? (
          <mark
            key={i}
            className="tw:rounded tw:px-1"
            style={{ background: T.primaryLight, color: T.primary }}
          >
            {part.slice(1, -1)}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  )
}

export function ClassicArtifactExamplesButton({
  narrow = false,
  guide,
  onGuideNeeded,
  origin,
}: {
  narrow?: boolean
  guide?: ArtifactsGuide | null
  onGuideNeeded?: () => void
  origin?: string | null
}) {
  const examples = classicExamples(useBrand().full)
  const [open, setOpen] = useState(false)
  const [pickedKey, setPickedKey] = useState<ClassicExampleKey>(examples[0]!.key)
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const picked = examples.find((e) => e.key === pickedKey) ?? examples[0]!
  const pick = (key: ClassicExampleKey) => {
    setPickedKey(key)
    setCopyState('idle')
    if (examples.find((example) => example.key === key)?.showsGuide) onGuideNeeded?.()
  }
  const copy = () => {
    void copyText(picked.prompt, { copied: null, failed: null }).then((copied) =>
      setCopyState(copied ? 'copied' : 'failed'),
    )
  }
  const walkthrough = picked.showsGuide ? guide : null
  const panel = (
    <section
      aria-labelledby="artifact-example-prompt-label"
      className={
        narrow
          ? 'tw:flex tw:min-w-0 tw:flex-col tw:gap-3 tw:px-3 tw:pb-2'
          : 'tw:flex tw:min-w-0 tw:flex-col tw:gap-4 tw:rounded-xl tw:p-6'
      }
      style={narrow ? undefined : { background: T.surfaceDim }}
    >
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h3
          id="artifact-example-prompt-label"
          className="tw:text-xs tw:font-semibold tw:uppercase"
          style={{ color: T.textMuted, letterSpacing: '0.06em', margin: 0 }}
        >
          Prompt for your assistant
        </h3>
        <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          Paste it into your assistant and fill in the highlighted parts.
        </p>
      </div>
      <p
        aria-label={`Prompt: ${picked.title}`}
        tabIndex={0}
        className="tw:rounded-lg tw:p-4"
        style={{
          margin: 0,
          fontSize: 15,
          lineHeight: 1.65,
          color: T.text,
          background: narrow ? T.surfaceDim : T.surface,
        }}
      >
        <ClassicPromptText prompt={picked.prompt} />
      </p>
      <div className="tw:mt-auto tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-3">
        <p className="tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
          <AppLink href={picked.docs} external style={{ color: T.link }}>
            Guide: {picked.docsLabel}
          </AppLink>
          {walkthrough && (
            <>
              {' '}
              <span aria-hidden>·</span>{' '}
              <AppLink
                href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}
                style={{ color: T.link }}
              >
                Walkthrough: {walkthrough.title}
              </AppLink>
            </>
          )}
        </p>
        <Button type="button" variant="primary" size="small" onClick={copy}>
          <Copy aria-hidden size={16} />
          {copyState === 'copied'
            ? 'Copied'
            : copyState === 'failed'
              ? 'Select and copy the text'
              : 'Copy prompt'}
        </Button>
      </div>
      <span className="tw:sr-only" aria-live="polite">
        {copyState === 'copied' ? 'Prompt copied' : ''}
      </span>
    </section>
  )
  return (
    <>
      <Tooltip tooltip="What can artifacts do?" triggerAsChild>
        <Button
          type="button"
          variant="invisible"
          size="icon-xs"
          aria-label="What can artifacts do?"
          onClick={() => {
            pick(examples[0]!.key)
            setOpen(true)
          }}
        >
          <Info aria-hidden size={18} />
        </Button>
      </Tooltip>
      <Modal open={open} onOpenChange={setOpen}>
        <Modal.Content size="large" data-artifact-examples="modal">
          <Modal.Header description="One stable link, every version kept, shared with exactly the people who should read it, and readable by their assistants too.">
            What can artifacts do?
          </Modal.Header>
          <Modal.Body>
            <div
              className="tw:grid tw:gap-6"
              style={{
                gridTemplateColumns: narrow ? 'minmax(0, 1fr)' : 'minmax(0, 300px) minmax(0, 1fr)',
              }}
            >
              <ChoiceList<ClassicExampleKey>
                label="Situations"
                value={picked.key}
                onChange={pick}
                items={examples.map((example) => ({
                  value: example.key,
                  title: example.title,
                  description: example.story,
                  leading: <ClassicExampleIcon example={example.key} size={32} />,
                  detail: narrow ? panel : undefined,
                }))}
              />
              {!narrow && panel}
            </div>
            <p className="tw:mt-6 tw:text-xs" style={{ color: T.textMuted, marginBottom: 0 }}>
              The Artifacts skills and the Artifacts assistant are in everyone&apos;s{' '}
              <AppLink href={LIBRARY_PATH} style={{ color: T.link }}>
                Library
              </AppLink>
              .
              {origin && (
                <>
                  {' '}
                  Other agents can read the same know-how at{' '}
                  <AppLink
                    href={`${origin}/skill`}
                    rel="noopener"
                    style={{ color: T.link, overflowWrap: 'anywhere' }}
                  >
                    {displayOrigin(origin)}/skill
                  </AppLink>
                  .
                </>
              )}
            </p>
          </Modal.Body>
        </Modal.Content>
      </Modal>
    </>
  )
}
