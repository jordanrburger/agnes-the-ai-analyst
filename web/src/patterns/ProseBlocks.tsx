import { Badge, Button, Modal } from '@keboola/design'
import { Markdown } from './markdown'
import { DIAGRAM_LANGUAGES } from './diagramLanguages'
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { ExpandableImage } from './ExpandableImage'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'
import './patterns.css'
import './ProseView.css'

export interface CapabilityKind {
  label: string
  color: 'amber-inverse' | 'gray-inverse'
}

export interface CapabilityStatus {
  tone?: StatusTone
  label?: string
  kind?: CapabilityKind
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
  title?: string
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

export function CapabilityChip({ chip }: { chip: CapabilityStatus }) {
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      {chip.kind && (
        <Badge variant="pill" color={chip.kind.color}>
          {chip.kind.label}
        </Badge>
      )}
      {chip.tone && <StatusMark tone={chip.tone} label={chip.label} />}
    </span>
  )
}

export function CapabilityGrid({ items }: { items: CapabilityItem[] }) {
  return (
    <ul className="prose-view__capabilities">
      {items.map((item) => (
        <li key={item.title} className="prose-view__capability">
          <div className="prose-view__capability-head">
            <h3 className="prose-view__capability-title">{item.title}</h3>
            {item.status && <CapabilityChip chip={item.status} />}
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

const VIEWBOX_SEPARATOR = /[\s,]+/

function viewBoxSize(svg: SVGSVGElement): { width: number; height: number } | null {
  const parts = svg.getAttribute('viewBox')?.trim().split(VIEWBOX_SEPARATOR).map(Number)
  if (!parts || parts.length !== 4) return null
  const [, , width = 0, height = 0] = parts
  return Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0
    ? { width, height }
    : null
}

function diagramSvg(root: ParentNode): SVGSVGElement | null {
  for (const svg of root.querySelectorAll('svg')) {
    if (svg.hasAttribute('viewBox') && !svg.closest('button')) return svg
  }
  return null
}

const HEX_IN_RGB = /rgb\((#[0-9a-fA-F]{3,8})(?:\s*\/\s*([\d.]+))?\)/g

function repairColors(text: string): string {
  return text.replace(HEX_IN_RGB, (_match, hex: string, alpha?: string) =>
    alpha === undefined
      ? hex
      : `color-mix(in srgb, ${hex} ${Math.round(Number(alpha) * 100)}%, transparent)`,
  )
}

function repairSvgColors(svg: SVGSVGElement): void {
  const style = svg.getAttribute('style')
  if (style && repairColors(style) !== style) svg.setAttribute('style', repairColors(style))
  for (const element of svg.querySelectorAll('style')) {
    const css = element.textContent ?? ''
    if (repairColors(css) !== css) element.textContent = repairColors(css)
  }
}

function keepNaturalSize(root: ParentNode): void {
  const svg = diagramSvg(root)
  const size = svg && viewBoxSize(svg)
  if (!svg || !size) return
  const width = String(Math.round(size.width))
  const height = String(Math.round(size.height))
  if (svg.getAttribute('width') !== width) svg.setAttribute('width', width)
  if (svg.getAttribute('height') !== height) svg.setAttribute('height', height)
  svg.style.removeProperty('max-width')
  repairSvgColors(svg)
}

function useNaturalSize(ref: RefObject<HTMLElement | null>): boolean {
  const [ready, setReady] = useState(false)
  useEffect(() => {
    const element = ref.current
    if (!element) return
    const apply = () => {
      keepNaturalSize(element)
      setReady(diagramSvg(element) !== null)
    }
    apply()
    const observer = new MutationObserver(apply)
    observer.observe(element, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [ref])
  return ready
}

export function DiagramFigure({
  source,
  title,
  caption,
  language = 'mermaid',
}: Omit<ProseDiagramBlock, 'kind'>) {
  const lang = DIAGRAM_LANGUAGES.includes(language) ? language : 'mermaid'
  const canvasRef = useRef<HTMLDivElement>(null)
  const ready = useNaturalSize(canvasRef)
  const name = title?.trim() || caption?.trim() || 'Diagram'
  const mountFullSize = useCallback((host: HTMLDivElement | null) => {
    const svg = canvasRef.current && diagramSvg(canvasRef.current)
    if (host && svg) host.replaceChildren(svg.cloneNode(true))
  }, [])
  return (
    <figure className="prose-view__figure prose-view__diagram">
      <div className="prose-view__diagram-scroll" tabIndex={0} role="group" aria-label={name}>
        <div ref={canvasRef} className="prose-view__diagram-canvas">
          <Markdown>{`\`\`\`${lang}\n${source}\n\`\`\``}</Markdown>
        </div>
      </div>
      <figcaption className="prose-view__figcaption prose-view__diagram-caption">
        {caption && <span>{caption}</span>}
        <Modal>
          <Modal.Trigger asChild>
            <Button variant="secondary" size="small" disabled={!ready}>
              Open full size
            </Button>
          </Modal.Trigger>
          <Modal.Content className="prose-view__diagram-dialog" aria-describedby={undefined}>
            <Modal.Header>{name}</Modal.Header>
            <Modal.Body>
              <div
                ref={mountFullSize}
                className="prose-view__diagram-full"
                tabIndex={0}
                role="group"
                aria-label={`${name} at full size`}
              />
            </Modal.Body>
          </Modal.Content>
        </Modal>
      </figcaption>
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
