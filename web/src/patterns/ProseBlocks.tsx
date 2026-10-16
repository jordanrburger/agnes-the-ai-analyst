import { Badge, DIAGRAM_LANGUAGES, Markdown } from '@keboola/design'
import { ExpandableImage } from './ExpandableImage'
import './patterns.css'
import './ProseView.css'

export type CapabilityTone = 'success' | 'warn' | 'neutral'

export interface CapabilityStatus {
  label: string
  tone: CapabilityTone
}

export interface CapabilityItem {
  title: string
  text: string
  requires?: string
  status?: CapabilityStatus
}

export interface ProseTextBlock {
  kind: 'prose'
  source: string
  id?: string
}

export interface ProseCapabilitiesBlock {
  kind: 'capabilities'
  items: CapabilityItem[]
  title?: string
  id?: string
}

export interface ProseScreenshotBlock {
  kind: 'screenshot'
  src: string
  alt: string
  width?: number
  height?: number
  caption?: string
}

export interface ProseDiagramBlock {
  kind: 'diagram'
  source: string
  caption?: string
  language?: string
}

export interface ProseDividerBlock {
  kind: 'divider'
  label: string
}

export type ProseDocBlock =
  | ProseTextBlock
  | ProseCapabilitiesBlock
  | ProseScreenshotBlock
  | ProseDiagramBlock
  | ProseDividerBlock

const TONE_COLOR = {
  success: 'green',
  warn: 'amber-inverse',
  neutral: 'gray-inverse',
} as const

export function CapabilityGrid({ items }: { items: CapabilityItem[] }) {
  return (
    <ul className="prose-view__capabilities">
      {items.map((item) => (
        <li key={item.title} className="prose-view__capability">
          <div className="prose-view__capability-head">
            <h3 className="prose-view__capability-title">{item.title}</h3>
            {item.status && (
              <Badge variant="pill" color={TONE_COLOR[item.status.tone]}>
                {item.status.label}
              </Badge>
            )}
          </div>
          <p className="prose-view__capability-text">{item.text}</p>
          {item.requires && <p className="prose-view__capability-requires">{item.requires}</p>}
        </li>
      ))}
    </ul>
  )
}

export function ScreenshotFigure({
  src,
  alt,
  width,
  height,
  caption,
}: Omit<ProseScreenshotBlock, 'kind'>) {
  return (
    <figure className="prose-view__figure">
      <ExpandableImage
        src={src}
        alt={alt}
        width={width}
        height={height}
        loading="lazy"
        className="prose-view__figure-image"
      />
      {caption && <figcaption className="prose-view__figcaption">{caption}</figcaption>}
    </figure>
  )
}

export function DiagramFigure({
  source,
  caption,
  language = 'mermaid',
}: Omit<ProseDiagramBlock, 'kind'>) {
  const lang = DIAGRAM_LANGUAGES.includes(language) ? language : 'mermaid'
  return (
    <figure className="prose-view__figure prose-view__diagram">
      <div className="prose-view__diagram-scroll" tabIndex={0} role="group" aria-label={caption}>
        <div className="prose-view__diagram-canvas">
          <Markdown>{`\`\`\`${lang}\n${source}\n\`\`\``}</Markdown>
        </div>
      </div>
      {caption && <figcaption className="prose-view__figcaption">{caption}</figcaption>}
    </figure>
  )
}

export function DividerBand({ label }: { label: string }) {
  return (
    <div className="prose-view__divider" role="separator" aria-label={label}>
      <span className="prose-view__divider-label">{label}</span>
    </div>
  )
}
