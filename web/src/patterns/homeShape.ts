import type { CSSProperties } from 'react'

export const HOME_SHAPE_KEY = 'agnes.home.last'

export const HOME_SIZES_KEY = 'agnes.home.shape'

export const widthBucket = (width: number) => Math.round(width / 160)

export interface HomeShapeView {
  tiles: number
  lead?: 'numbers' | 'card'
  cells?: number
  leadPx?: number
}

export function readHomeShape(
  shapeRaw: string | null,
  sizesRaw: string | null,
  width: number,
  viewer: string | null,
): HomeShapeView | null {
  try {
    const shape = JSON.parse(shapeRaw || 'null') as Record<string, unknown> | null
    if (!shape || shape.kind !== 'start' || !Array.isArray(shape.steps)) return null
    if (shape.steps.length === 0 || !viewer || shape.user !== viewer) return null
    const view: HomeShapeView = { tiles: Math.min(shape.steps.length, 4) }
    const lead = Array.isArray(shape.lead) ? shape.lead : []
    if (lead.length === 0) return view
    view.lead = lead.length === 1 && lead[0] === 'numbers' ? 'numbers' : 'card'
    const sizes = JSON.parse(sizesRaw || 'null') as Record<string, unknown> | null
    const cells = sizes ? sizes['numbers:cells'] : undefined
    if (typeof cells === 'number') view.cells = Math.min(Math.max(cells, 1), 4)
    if (typeof shape.leadPx === 'number' && shape.leadAt === Math.round(width / 160))
      view.leadPx = shape.leadPx
    return view
  } catch {
    return null
  }
}

function viewerFrom(bootstrap: string | null | undefined): string | null {
  try {
    const id = (JSON.parse(bootstrap || 'null') as { user?: { id?: unknown } } | null)?.user?.id
    return id === undefined || id === null || id === '' ? null : String(id)
  } catch {
    return null
  }
}

type ShapeAttrs = {
  'data-shape'?: 'start'
  'data-tiles'?: string
  'data-lead'?: 'numbers' | 'card'
  'data-cells'?: string
  style?: CSSProperties
}

export function rememberedShape(): ShapeAttrs {
  if (typeof window === 'undefined') return {}
  try {
    const view = readHomeShape(
      window.localStorage.getItem(HOME_SHAPE_KEY),
      window.localStorage.getItem(HOME_SIZES_KEY),
      window.innerWidth,
      viewerFrom(document.getElementById('agnes-bootstrap')?.textContent),
    )
    if (!view) return {}
    return {
      'data-shape': 'start',
      'data-tiles': String(view.tiles),
      ...(view.lead ? { 'data-lead': view.lead } : {}),
      ...(view.cells ? { 'data-cells': String(view.cells) } : {}),
      ...(view.leadPx ? { style: { '--home-lead': `${view.leadPx}px` } as CSSProperties } : {}),
    }
  } catch {
    return {}
  }
}

export const HOME_SHAPE_SCRIPT = `(function(s){try{var e=s.parentElement,d=e.dataset,b=document.getElementById('agnes-bootstrap'),u=null;try{var j=JSON.parse(b?b.textContent:'null');u=j&&j.user&&j.user.id!=null&&j.user.id!==''?String(j.user.id):null}catch(x){}var v=(${readHomeShape.toString()})(localStorage.getItem(${JSON.stringify(HOME_SHAPE_KEY)}),localStorage.getItem(${JSON.stringify(HOME_SIZES_KEY)}),innerWidth,u);if(!v)return;d.shape='start';d.tiles=String(v.tiles);if(v.lead)d.lead=v.lead;if(v.cells)d.cells=String(v.cells);if(v.leadPx)e.style.setProperty('--home-lead',v.leadPx+'px')}catch(x){}})(document.currentScript)`
