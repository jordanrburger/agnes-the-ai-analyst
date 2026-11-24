import { Badge, Button, Modal } from '@keboola/design'
import { Maximize2, Minus, Plus, Scan } from '@keboola/design/icons'
import { Markdown } from './markdown'
import { DIAGRAM_LANGUAGES } from './diagramLanguages'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { diagramFullScreenOn } from './diagramFullScreen'
import {
  DIAGRAM_ZOOM_STEP,
  MAX_DIAGRAM_SCALE,
  MIN_DIAGRAM_SCALE,
  diagramSize,
  fitDiagram,
  zoomDiagram,
  type DiagramSize,
  type DiagramView,
} from './diagramView'
import { ExpandableImage } from './ExpandableImage'
import { IconButton } from './IconButton'
import { formatPercent } from './numberFormat'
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
  const [viewing, setViewing] = useState<string | null>(null)
  return (
    <figure className="prose-view__figure prose-view__diagram">
      <div className="prose-view__diagram-scroll" tabIndex={0} role="group" aria-label={name}>
        <div ref={canvasRef} className="prose-view__diagram-canvas">
          <Markdown>{`\`\`\`${lang}\n${source}\n\`\`\``}</Markdown>
        </div>
      </div>
      <figcaption className="prose-view__figcaption prose-view__diagram-caption">
        {caption && <span>{caption}</span>}
        {diagramFullScreenOn() ? (
          <>
            <Button
              variant="secondary"
              size="small"
              disabled={!ready}
              disabledReason={ready ? undefined : 'The diagram is still being drawn'}
              onClick={() => {
                const svg = canvasRef.current && diagramSvg(canvasRef.current)
                if (svg) setViewing(svg.outerHTML)
              }}
            >
              Open full screen
            </Button>
            <DiagramViewer
              open={viewing !== null}
              name={name}
              svg={viewing ?? ''}
              onClose={() => setViewing(null)}
            />
          </>
        ) : (
          <Modal>
            <Modal.Trigger asChild>
              <Button
                variant="secondary"
                size="small"
                disabled={!ready}
                disabledReason={ready ? undefined : 'The diagram is still being drawn'}
              >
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
        )}
      </figcaption>
    </figure>
  )
}

export const diagramViewerHost = 'prose-view__diagram-host'

const PAN_STEP = 48
const WHEEL_ZOOM = 0.002
const PAN_KEYS: Record<string, [number, number]> = {
  ArrowLeft: [PAN_STEP, 0],
  ArrowRight: [-PAN_STEP, 0],
  ArrowUp: [0, PAN_STEP],
  ArrowDown: [0, -PAN_STEP],
}

function drawableSvg(markup: string): SVGSVGElement | null {
  const template = document.createElement('template')
  template.innerHTML = markup
  const svg = template.content.querySelector('svg')
  if (!svg) return null
  for (const element of [svg, ...svg.querySelectorAll('*')]) {
    if (element.localName === 'script') {
      element.remove()
      continue
    }
    for (const { name } of Array.from(element.attributes))
      if (name.toLowerCase().startsWith('on')) element.removeAttribute(name)
  }
  const size = diagramSize(svg)
  if (size) {
    svg.setAttribute('width', String(size.width))
    svg.setAttribute('height', String(size.height))
  }
  svg.style.removeProperty('max-width')
  repairSvgColors(svg)
  return svg
}

function measured(svg: SVGSVGElement): DiagramSize | null {
  const size = diagramSize(svg)
  if (size) return size
  const rect = svg.getBoundingClientRect()
  return rect.width > 0 && rect.height > 0 ? { width: rect.width, height: rect.height } : null
}

function DiagramViewerContent({ name, svg }: { name: string; svg: string }) {
  const viewport = useRef<HTMLDivElement>(null)
  const stage = useRef<HTMLDivElement>(null)
  const natural = useRef<DiagramSize | null>(null)
  const drag = useRef<{ pointer: number; x: number; y: number; from: DiagramView } | null>(null)
  const moved = useRef(false)
  const [view, setView] = useState<DiagramView>({ scale: 1, x: 0, y: 0 })
  const move = useCallback((next: DiagramView | ((current: DiagramView) => DiagramView)) => {
    moved.current = true
    setView(next)
  }, [])
  const box = useCallback(
    (): DiagramSize => ({
      width: viewport.current?.clientWidth ?? 0,
      height: viewport.current?.clientHeight ?? 0,
    }),
    [],
  )
  const fit = useCallback(() => {
    moved.current = false
    if (natural.current) setView(fitDiagram(box(), natural.current))
  }, [box])
  const zoomBy = (factor: number) => {
    const { width, height } = box()
    move((current) => zoomDiagram(current, factor, { x: width / 2, y: height / 2 }))
  }
  useLayoutEffect(() => {
    const host = stage.current
    const drawn = drawableSvg(svg)
    if (!host || !drawn) return
    host.replaceChildren(drawn)
    natural.current = measured(drawn)
    fit()
  }, [svg, fit])
  useLayoutEffect(() => {
    const host = stage.current
    if (host) host.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})`
  }, [view])
  useEffect(() => {
    const element = viewport.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (!moved.current) fit()
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [fit])
  useEffect(() => {
    const element = viewport.current
    if (!element) return
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      if (event.ctrlKey || event.metaKey) {
        const rect = element.getBoundingClientRect()
        const at = { x: event.clientX - rect.left, y: event.clientY - rect.top }
        move((current) => zoomDiagram(current, Math.exp(-event.deltaY * WHEEL_ZOOM), at))
      } else {
        move((current) => ({
          ...current,
          x: current.x - event.deltaX,
          y: current.y - event.deltaY,
        }))
      }
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [move])
  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.currentTarget.setPointerCapture?.(event.pointerId)
    drag.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, from: view }
  }
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const start = drag.current
    if (!start || start.pointer !== event.pointerId) return
    move({
      ...start.from,
      x: start.from.x + event.clientX - start.x,
      y: start.from.y + event.clientY - start.y,
    })
  }
  const onPointerEnd = () => {
    drag.current = null
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const pan = PAN_KEYS[event.key]
    if (event.key === '+' || event.key === '=') zoomBy(DIAGRAM_ZOOM_STEP)
    else if (event.key === '-') zoomBy(1 / DIAGRAM_ZOOM_STEP)
    else if (event.key === '0') fit()
    else if (pan) move((current) => ({ ...current, x: current.x + pan[0], y: current.y + pan[1] }))
    else return
    event.preventDefault()
  }
  return (
    <>
      <Modal.Header
        description="Drag to move. Hold Ctrl or ⌘ and scroll to zoom."
        actions={
          <span className="prose-view__diagram-tools" role="group" aria-label="Zoom">
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Zoom out"
              disabled={view.scale <= MIN_DIAGRAM_SCALE}
              disabledReason={
                view.scale <= MIN_DIAGRAM_SCALE ? 'Already at the smallest zoom' : undefined
              }
              onClick={() => zoomBy(1 / DIAGRAM_ZOOM_STEP)}
            >
              <Minus />
            </IconButton>
            <span className="prose-view__diagram-scale" aria-live="polite">
              {formatPercent(view.scale)}
            </span>
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Zoom in"
              disabled={view.scale >= MAX_DIAGRAM_SCALE}
              disabledReason={
                view.scale >= MAX_DIAGRAM_SCALE ? 'Already at the largest zoom' : undefined
              }
              onClick={() => zoomBy(DIAGRAM_ZOOM_STEP)}
            >
              <Plus />
            </IconButton>
            <IconButton variant="invisible" size="icon-sm" label="Fit to view" onClick={fit}>
              <Scan />
            </IconButton>
          </span>
        }
      >
        {name}
      </Modal.Header>
      <Modal.Body className="prose-view__diagram-viewer-body">
        <div
          ref={viewport}
          className="prose-view__diagram-viewport"
          tabIndex={0}
          role="group"
          aria-label={name}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerEnd}
          onPointerCancel={onPointerEnd}
          onKeyDown={onKeyDown}
        >
          <div ref={stage} className="prose-view__diagram-stage" />
        </div>
      </Modal.Body>
    </>
  )
}

export interface DiagramViewerProps {
  open: boolean
  name: string
  svg: string
  onClose: () => void
}

export function DiagramViewer({ open, name, svg, onClose }: DiagramViewerProps) {
  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <Modal.Content className="prose-view__diagram-viewer">
        <DiagramViewerContent name={name} svg={svg} />
      </Modal.Content>
    </Modal>
  )
}

function OpenDiagramViewer({ svg }: { svg: string }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <IconButton
        variant="invisible"
        size="icon-sm"
        label="Open full screen"
        onClick={() => setOpen(true)}
      >
        <Maximize2 />
      </IconButton>
      <DiagramViewer open={open} name="Diagram" svg={svg} onClose={() => setOpen(false)} />
    </>
  )
}

export const diagramViewerAction = (svg: string): ReactNode => <OpenDiagramViewer svg={svg} />

export function DividerBand({ label }: { label: string }) {
  return (
    <div className="prose-view__divider" role="separator" aria-label={label}>
      <span className="prose-view__divider-label">{label}</span>
    </div>
  )
}
