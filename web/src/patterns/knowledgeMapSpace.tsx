import { useCallback, useEffect, useRef, useState } from 'react'
import ForceGraph3D, { type ForceGraphMethods, type NodeObject } from 'react-force-graph-3d'
import SpriteText from 'three-spritetext'
import { Group, Vector2 } from 'three'
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js'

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
  immersive: boolean
  inset: number
  colour: (group: string) => string
  dim: (colour: string) => string
  ink: { text: string; line: string; font: string }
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
  immersive,
  inset,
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
  const fitted = useRef(false)
  const [engaged, setEngaged] = useState(false)

  const fitPadding = immersive ? FIT_PADDING : -Math.round(height * 0.22)
  const orbit = useCallback(() => graph.current?.controls() as OrbitLike | undefined, [])

  useEffect(() => {
    const methods = graph.current
    if (!methods || ready.current) return
    ready.current = true
    const bloom = new UnrealBloomPass(new Vector2(width, height), 0.42, 0.4, 0.28)
    methods.postProcessingComposer().addPass(bloom)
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
      { setViewOffset?: (...a: number[]) => void; clearViewOffset?: () => void } | undefined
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
          if (chosen) {
            const ids = near(chosen)
            methods.zoomToFit(0, FOCUS_PADDING, (n) => ids.has(String(n.id)))
          } else methods.zoomToFit(0, fitPadding)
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
    graph.current.zoomToFit(1100, FOCUS_PADDING, (n) => ids.has(String(n.id)))
  }, [selectedId, around, fitPadding])

  const nodeColour = useCallback(
    (node: Node3D) => {
      const base = colour(node.group)
      return focus !== null && !focus.has(String(node.id)) ? dim(base) : base
    },
    [colour, dim, focus],
  )

  const nodeLabel = useCallback(
    (node: Node3D) => {
      const id = String(node.id)
      const chosen = id === selectedId
      const wanted = chosen || (focus !== null ? focus.has(id) : labelled.has(id))
      if (!wanted) return new Group()
      const sprite = new SpriteText(label(node.label, chosen), chosen ? 8 : 6)
      sprite.color = ink.text
      sprite.material.opacity = chosen ? 1 : 0.82
      sprite.material.transparent = true
      sprite.fontFace = ink.font
      sprite.fontWeight = chosen ? '600' : '500'
      sprite.material.depthWrite = false
      sprite.position.y = 8 + Math.sqrt(node.weight ?? 1) * 1.6
      return sprite
    },
    [selectedId, focus, labelled, label, ink],
  )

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
      onPointerDown={() => setEngaged(true)}
      onPointerLeave={() => setEngaged(false)}
    >
      <ForceGraph3D<SpaceNode, SpaceLink>
        ref={graph}
        graphData={{ nodes, links }}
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
        nodeThreeObject={nodeLabel}
        nodeThreeObjectExtend
        nodeLabel={() => ''}
        linkColor={(link) => (linkTouches(link) ? ink.text : ink.line)}
        linkOpacity={0.28}
        linkWidth={(link) => (linkTouches(link) ? 0.8 : 0)}
        linkDirectionalParticles={(link) => (linkTouches(link) ? 3 : 0)}
        linkDirectionalParticleWidth={1.6}
        linkDirectionalParticleSpeed={0.008}
        warmupTicks={60}
        cooldownTicks={140}
        onEngineStop={() => {
          if (fitted.current) return
          fitted.current = true
          if (selectedId) {
            const ids = around(selectedId)
            graph.current?.zoomToFit(900, FOCUS_PADDING, (n) => ids.has(String(n.id)))
          } else graph.current?.zoomToFit(900, fitPadding)
        }}
        onNodeHover={(node) => onHover(node ? String(node.id) : null)}
        onNodeClick={(node) => onSelect?.(String(node.id))}
        onBackgroundClick={() => onSelect?.(null)}
      />
    </div>
  )
}
