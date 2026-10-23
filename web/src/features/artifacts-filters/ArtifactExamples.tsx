import { Button, Card, Modal, Tooltip } from '@keboola/design'
import { ArrowRight, Check, Copy, Info } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState, type CSSProperties } from 'react'
import { ChoiceList, KindGlyph, KindTile } from '../../patterns'
import { T } from './styles'
import type { FiltersApi } from './api'
import { NewArtifactButton } from './Menus'
import { MakeScene, useTyped, type SceneKey } from './MakeScenes'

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
  note?: string
  origin?: string | null
}

export const ARTIFACTS_GUIDE_KEYWORD = 'artifacts-guide'
export const LIBRARY_PATH = '/library'

const DOCS = '/marketplace/curated/agnes-builtin/artifact-publisher/skill/'
const APP_DOCS = '/marketplace/curated/agnes-builtin/data-app-builder/skill/agnes-data-apps-extras'

export const MADE_HERE = 'Ask Agnes for a page to read or an app to use.'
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

function copyText(text: string): Promise<void> {
  if (navigator.clipboard)
    return navigator.clipboard.writeText(text).catch(() => copyWithSelection(text))
  return copyWithSelection(text)
}

function copyWithSelection(text: string): Promise<void> {
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const host = active?.closest('[role="dialog"]') ?? document.body
  return new Promise((resolve, reject) => {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    host.appendChild(area)
    area.select()
    try {
      if (document.execCommand('copy')) resolve()
      else reject(new Error('copy failed'))
    } catch (error) {
      reject(error)
    } finally {
      host.removeChild(area)
      active?.focus()
    }
  })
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
    <svg viewBox="0 0 240 180" fill="none" aria-hidden width="100%" style={{ display: 'block' }}>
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
            ? MADE_HERE
            : 'One stable link, every version kept, shared with exactly the people who should read it, and readable by their assistants too.'}
        </p>
        <div className="tw:mb-3 tw:flex tw:flex-wrap tw:gap-2">
          <NewArtifactButton />
          <Button asChild variant="secondary" size="small">
            <a href={LIBRARY_PATH}>Get the Artifacts skills</a>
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
              <a
                href={`${origin}/skill`}
                rel="noopener"
                style={{ color: T.link, overflowWrap: 'anywhere' }}
              >
                {displayOrigin(origin)}/skill
              </a>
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
    copyText(example.prompt).then(
      () => setCopyState('copied'),
      () => setCopyState('failed'),
    )
  }
  const walkthrough = example?.showsGuide ? guide : null
  return (
    <Modal open={example !== null} onOpenChange={(next) => !next && onClose()}>
      {example && (
        <Modal.Content size="medium">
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
              <a href={example.docs} target="_blank" rel="noopener" style={{ color: T.link }}>
                Guide: {example.docsLabel}
              </a>
              {walkthrough && (
                <>
                  {' '}
                  <span aria-hidden>·</span>{' '}
                  <a
                    href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}
                    style={{ color: T.link }}
                  >
                    Walkthrough: {walkthrough.title}
                  </a>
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

export function ArtifactExamples({
  narrow = false,
  apps = false,
  guide,
  note,
  origin,
}: ArtifactExamplesProps) {
  const [trying, setTrying] = useState<ArtifactExample | null>(null)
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
          <FullCard key={example.key} example={example} onTry={setTrying} />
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

export function ArtifactExamplesButton({
  narrow = false,
  apps = false,
  guide,
}: {
  narrow?: boolean
  apps?: boolean
  guide?: ArtifactsGuide | null
  origin?: string | null
}) {
  const examples = examplesFor(apps)
  const title = apps ? 'What can you make here?' : 'What can artifacts do?'
  const [open, setOpen] = useState(false)
  const [pickedKey, setPickedKey] = useState<ExampleKey>(examples[0]!.key)
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const picked = examples.find((e) => e.key === pickedKey) ?? examples[0]!
  const pick = (key: ExampleKey) => {
    setPickedKey(key)
    setCopyState('idle')
  }
  const copy = () => {
    copyText(picked.prompt).then(
      () => setCopyState('copied'),
      () => setCopyState('failed'),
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
              <a href={`/artifacts/${encodeURIComponent(walkthrough.id)}`}>
                Walkthrough: {walkthrough.title}
              </a>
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
              Ask Agnes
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
          <Modal.Header description={apps ? MADE_HERE : PAGES_ONLY}>{title}</Modal.Header>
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
                    group: apps ? (example.kind === 'page' ? 'Pages' : 'Apps') : undefined,
                    detail: narrow ? stage : undefined,
                  }))}
                />
                <p className="make-guide__how">
                  <a href={picked.docs} target="_blank" rel="noopener">
                    How it works: {picked.docsLabel} ↗
                  </a>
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
