import '../../randomUuidPolyfill'
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { TooltipProvider } from '@keboola/design'
import { StateView } from '../../patterns'
import type { FlowEdgeSpec, FlowNodeSpec } from '../../patterns/flowLayout'
import '../../../../app/web/static/css/design-tokens.css'
import '../../../../app/web/static/css/color-scales.css'
import '../../../../app/web/static/css/color-roles.css'
import '../../styles.css'
import '../../patterns/patterns.css'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

type PageMapNode = {
  id: string
  title: string
  url: string
  home: boolean
  unreachable: boolean
}

type PageMapData = {
  nodes: PageMapNode[]
  edges: { source: string; target: string }[]
  complete: boolean
}

function PageMap({ data }: { data: PageMapData }) {
  const nodes: FlowNodeSpec[] = data.nodes.map((node) => ({
    id: node.id,
    shape: 'card',
    tone: node.home ? 'trigger' : 'flow',
    glyph: 'page',
    title: node.title,
    kindLabel: node.home ? 'Home page' : 'Page',
    detail: node.unreachable ? 'Not linked from the home page' : undefined,
    href: node.url,
  }))
  const edges: FlowEdgeSpec[] = data.edges.map((edge) => ({
    from: edge.source,
    to: edge.target,
  }))
  return (
    <Suspense fallback={<StateView state="loading" message="Drawing the map of pages…" />}>
      <FlowDiagram
        label="Map of pages and the links between them"
        nodes={nodes}
        edges={edges}
        selectedId={null}
        panOnDrag
      />
    </Suspense>
  )
}

const scheme = matchMedia('(prefers-color-scheme: dark)')
const applyTheme = () => {
  document.documentElement.dataset.theme = scheme.matches ? 'dark' : 'light'
}
applyTheme()
scheme.addEventListener('change', applyTheme)

const mount = document.getElementById('page-map')
const bootstrap = document.getElementById('page-map-data')
if (mount && bootstrap?.textContent) {
  const data = JSON.parse(bootstrap.textContent) as PageMapData
  createRoot(mount).render(
    <StrictMode>
      <TooltipProvider>
        <PageMap data={data} />
      </TooltipProvider>
    </StrictMode>,
  )
}
