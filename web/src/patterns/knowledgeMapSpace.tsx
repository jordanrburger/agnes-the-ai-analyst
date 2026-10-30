import { useCallback, useEffect, useMemo, useRef, useState, type ComponentProps } from 'react'
import ForceGraph3D, { type ForceGraphMethods, type NodeObject } from 'react-force-graph-3d'
import { Group, Vector2 } from 'three'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'
import { CSS2DObject, CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js'

export interface SpaceNode {
  id: string
  label: string
  group: string
  weight?: number
}

export interface SpaceLink {
  source: string | SpaceNode
  target: string | SpaceNode
  label?: string
}

type Node3D = NodeObject<SpaceNode>
type Methods3D = ForceGraphMethods<Node3D>

export interface KnowledgeMapSpaceProps {
  nodes: SpaceNode[]
  links: SpaceLink[]
  width: number
  height: number
  background: string
  glow: boolean
  immersive: boolean
  inset: number
  command?: { kind: 'in' | 'out' | 'fit'; at: number } | null
  colour: (group: string) => string
  dim: (colour: string) => string
  ink: { line: string }
  focus: ReadonlySet<string> | null
  labelled: ReadonlySet<string>
  selectedId: string | null
  paused: boolean
  label: (text: string, full: boolean) => string
  onHover: (id: string | null) => void
  onSelect?: (id: string | null) => void
}

const FIT_PADDING = 24
const FOCUS_PADDING = 90
const ROTATE_SPEED = 0.45

const GRAVITY = 0.035

function gravityForce() {
  let nodes: Node3D[] = []
  return Object.assign(
    (alpha: number) => {
      for (const node of nodes) {
        node.vx = (node.vx ?? 0) - (node.x ?? 0) * GRAVITY * alpha
        node.vy = (node.vy ?? 0) - (node.y ?? 0) * GRAVITY * alpha
        node.vz = (node.vz ?? 0) - (node.z ?? 0) * GRAVITY * alpha
      }
    },
    {
      initialize: (next: Node3D[]) => {
        nodes = next
      },
    },
  )
}

const endId = (end: unknown): string =>
  typeof end === 'object' && end !== null ? String((end as { id?: unknown }).id) : String(end)

interface OrbitLike {
  target?: { x: number; y: number; z: number }
  autoRotate?: boolean
  autoRotateSpeed?: number
  enableZoom?: boolean
  enableDamping?: boolean
}

export default function KnowledgeMapSpace({
  nodes,
  links,
  width,
  height,
  background,
  glow,
  immersive,
  inset,
  command = null,
  colour,
  dim,
  ink,
  focus,
  labelled,
  selectedId,
  paused,
  label,
  onHover,
  onSelect,
}: KnowledgeMapSpaceProps) {
  const graph = useRef<Methods3D | undefined>(undefined)
  const frame = useRef<HTMLDivElement>(null)
  const ready = useRef(false)
  const bloom = useRef<UnrealBloomPass | null>(null)
  const labels = useMemo(() => {
    const renderer = new CSS2DRenderer()
    renderer.domElement.className = 'knowledge-map__labels'
    return renderer
  }, [])
  const fitted = useRef(false)
  const [engaged, setEngaged] = useState(false)

  const fitPadding = immersive ? FIT_PADDING : -Math.round(height * 0.22)
  const orbit = useCallback(() => graph.current?.controls() as OrbitLike | undefined, [])

  useEffect(() => {
    const methods = graph.current
    if (!methods || ready.current) return
    ready.current = true
    bloom.current = new UnrealBloomPass(new Vector2(width, height), 0.42, 0.4, 0.28)
    bloom.current.enabled = glow
    methods.postProcessingComposer().addPass(bloom.current)
    methods.d3Force('gravity', gravityForce() as never)
    methods.d3ReheatSimulation()
    const controls = orbit()
    if (controls) {
      controls.autoRotate = true
      controls.autoRotateSpeed = ROTATE_SPEED
      controls.enableDamping = true
      controls.enableZoom = immersive
    }
  })

  useEffect(() => {
    if (bloom.current) bloom.current.enabled = glow
  }, [glow])

  useEffect(() => {
    const methods = graph.current
    if (!methods || !command) return
    if (command.kind === 'fit') {
      methods.zoomToFit(600, fitPadding)
      return
    }
    const at = (methods.camera() as unknown as { position: { x: number; y: number; z: number } })
      .position
    const target = orbit()?.target ?? { x: 0, y: 0, z: 0 }
    const scale = command.kind === 'in' ? 0.7 : 1.4
    methods.cameraPosition(
      {
        x: target.x + (at.x - target.x) * scale,
        y: target.y + (at.y - target.y) * scale,
        z: target.z + (at.z - target.z) * scale,
      },
      undefined,
      400,
    )
  }, [command, fitPadding, orbit])

  useEffect(() => {
    const controls = orbit()
    if (!controls) return
    controls.enableZoom = immersive || engaged
    controls.autoRotate = !engaged && !selectedId
  }, [engaged, selectedId, orbit, immersive])

  useEffect(() => {
    if (!graph.current) return
    if (paused) graph.current.pauseAnimation()
    else graph.current.resumeAnimation()
  }, [paused])

  const around = useCallback(
    (id: string) => {
      const ids = new Set([id])
      for (const link of links) {
        const a = endId(link.source)
        const b = endId(link.target)
        if (a === id) ids.add(b)
        if (b === id) ids.add(a)
      }
      return ids
    },
    [links],
  )

  useEffect(() => {
    const camera = graph.current?.camera() as
      | { setViewOffset?: (...a: number[]) => void; clearViewOffset?: () => void }
      | undefined
    if (!camera?.setViewOffset) return
    const shift = width > 900 ? Math.min(inset / 2, width / 3) : 0
    if (shift > 0) camera.setViewOffset(width, height, shift, 0, width, height)
    else camera.clearViewOffset?.()
  }, [inset, width, height])

  useEffect(() => {
    fitted.current = false
  }, [nodes])

  const latest = useRef({ selectedId, around })
  useEffect(() => {
    latest.current = { selectedId, around }
  })

  useEffect(() => {
    let tries = 0
    const timer = window.setInterval(() => {
      tries += 1
      const methods = graph.current
      if (methods) {
        window.clearInterval(timer)
        window.setTimeout(() => {
          const { selectedId: chosen, around: near } = latest.current
          const ids = chosen ? near(chosen) : null
          if (ids && ids.size > 1) methods.zoomToFit(0, FOCUS_PADDING, (n) => ids.has(String(n.id)))
          else methods.zoomToFit(0, fitPadding)
        }, 60)
      } else if (tries > 50) window.clearInterval(timer)
    }, 100)
    return () => window.clearInterval(timer)
  }, [nodes, width, height, fitPadding])

  useEffect(() => {
    if (!graph.current || !fitted.current) return
    if (!selectedId) {
      graph.current.zoomToFit(900, fitPadding)
      return
    }
    const ids = around(selectedId)
    if (ids.size < 2) graph.current.zoomToFit(900, fitPadding)
    else graph.current.zoomToFit(1100, FOCUS_PADDING, (n) => ids.has(String(n.id)))
  }, [selectedId, around, fitPadding])

  const nodeColour = useCallback(
    (node: Node3D) => {
      const base = colour(node.group)
      return focus !== null && !focus.has(String(node.id)) ? dim(base) : base
    },
    [colour, dim, focus],
  )

  const graphData = useMemo(() => ({ nodes, links }), [nodes, links])

  const tags = useRef(new Map<string, { element: HTMLDivElement; tag: CSS2DObject }>())
  const labelState = useRef({ selectedId, focus, labelled, label })
  labelState.current = { selectedId, focus, labelled, label }

  const paintLabel = useCallback(
    (entry: { element: HTMLDivElement; tag: CSS2DObject }, id: string, text: string) => {
      const state = labelState.current
      const chosen = id === state.selectedId
      const wanted = chosen || (state.focus !== null ? state.focus.has(id) : state.labelled.has(id))
      entry.tag.visible = wanted
      if (!wanted) entry.element.style.display = 'none'
      entry.element.textContent = state.label(text, chosen)
      if (chosen) entry.element.dataset.chosen = ''
      else delete entry.element.dataset.chosen
    },
    [],
  )

  const drawLabel = useCallback(
    (node: Node3D) => {
      const id = String(node.id)
      let entry = tags.current.get(id)
      if (!entry) {
        const element = document.createElement('div')
        element.className = 'knowledge-map__label'
        const tag = new CSS2DObject(element)
        tag.visible = false
        entry = { element, tag }
        tags.current.set(id, entry)
      }
      entry.tag.position.y = 6 + Math.sqrt(node.weight ?? 1) * 1.6
      paintLabel(entry, id, node.label)
      const holder = new Group()
      holder.add(entry.tag)
      return holder
    },
    [paintLabel],
  )

  useEffect(() => {
    const present = new Set(nodes.map((n) => String(n.id)))
    for (const [id, entry] of tags.current) {
      if (present.has(id)) continue
      entry.tag.removeFromParent()
      entry.element.remove()
      tags.current.delete(id)
    }
    for (const node of nodes) {
      const id = String(node.id)
      const entry = tags.current.get(id)
      if (entry) paintLabel(entry, id, node.label)
    }
  })

  useEffect(() => {
    const live = tags.current
    return () => {
      for (const entry of live.values()) entry.element.remove()
      live.clear()
    }
  }, [])

  const linkTouches = useCallback(
    (link: SpaceLink) => {
      const id = selectedId
      return id !== null && (endId(link.source) === id || endId(link.target) === id)
    },
    [selectedId],
  )

  return (
    <div
      ref={frame}
      onPointerEnter={() => setEngaged(true)}
      onPointerMove={() => {
        if (!engaged) setEngaged(true)
      }}
      onPointerLeave={() => setEngaged(false)}
    >
      <ForceGraph3D<SpaceNode, SpaceLink>
        {...({ extraRenderers: [labels] } as Partial<ComponentProps<typeof ForceGraph3D>>)}
        ref={graph}
        graphData={graphData}
        enableNodeDrag={false}
        width={width}
        height={height}
        backgroundColor={background}
        showNavInfo={false}
        controlType="orbit"
        nodeId="id"
        nodeRelSize={3.2}
        nodeVal={(node) => 1 + (node.weight ?? 1)}
        nodeResolution={18}
        nodeOpacity={0.95}
        nodeColor={nodeColour}
        nodeThreeObject={drawLabel}
        nodeThreeObjectExtend
        nodeLabel={() => ''}
        linkColor={() => ink.line}
        linkOpacity={0.28}
        linkWidth={(link) => (linkTouches(link) ? 0.8 : 0)}
        linkDirectionalParticles={(link) => (linkTouches(link) ? 3 : 0)}
        linkDirectionalParticleWidth={1.6}
        linkDirectionalParticleSpeed={0.008}
        warmupTicks={60}
        cooldownTicks={140}
        onEngineStop={() => {
          for (const node of nodes as Node3D[]) {
            node.fx = node.x
            node.fy = node.y
            node.fz = node.z
          }
          if (fitted.current) return
          fitted.current = true
          const ids = selectedId ? around(selectedId) : null
          if (ids && ids.size > 1)
            graph.current?.zoomToFit(900, FOCUS_PADDING, (n) => ids.has(String(n.id)))
          else graph.current?.zoomToFit(900, fitPadding)
        }}
        onNodeHover={(node) => onHover(node ? String(node.id) : null)}
        onNodeClick={(node) => onSelect?.(String(node.id))}
        onBackgroundClick={() => onSelect?.(null)}
      />
    </div>
  )
}
