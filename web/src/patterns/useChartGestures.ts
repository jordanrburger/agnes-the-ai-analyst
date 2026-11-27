import { useEffect, type RefObject } from 'react'
import { zoomAt, pinchView, type ChartView, type Point } from './orgChartView'

const DRAG_FROM = 5
const WHEEL_ZOOM = 0.0125

export function useChartGestures({
  viewport,
  view,
  commit,
}: {
  viewport: RefObject<HTMLElement | null>
  view: () => ChartView
  commit: (next: ChartView, animate?: boolean) => void
}) {
  useEffect(() => {
    const el = viewport.current
    if (!el) return
    const pointers = new Map<number, Point>()
    let drag: { x: number; y: number; view: ChartView; moved: boolean } | null = null
    let pinch: { view: ChartView; from: [Point, Point] } | null = null
    let suppress = false
    const local = (event: { clientX: number; clientY: number }): Point => {
      const box = el.getBoundingClientRect()
      return { x: event.clientX - box.left, y: event.clientY - box.top }
    }
    const pair = (): [Point, Point] => {
      const [a, b] = [...pointers.values()]
      return [a as Point, b as Point]
    }
    const down = (event: PointerEvent) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return
      if ((event.target as Element).closest('[data-chart-ui]')) return
      pointers.set(event.pointerId, local(event))
      suppress = false
      if (pointers.size === 1) drag = { ...local(event), view: view(), moved: false }
      else if (pointers.size === 2) {
        pinch = { view: view(), from: pair() }
        drag = null
        suppress = true
      }
    }
    const move = (event: PointerEvent) => {
      if (!pointers.has(event.pointerId)) return
      pointers.set(event.pointerId, local(event))
      if (pinch && pointers.size === 2) {
        commit(pinchView(pinch.view, pinch.from, pair()))
        pinch = { view: view(), from: pair() }
        return
      }
      if (!drag) return
      const at = local(event)
      const dx = at.x - drag.x
      const dy = at.y - drag.y
      if (!drag.moved) {
        if (Math.hypot(dx, dy) < DRAG_FROM) return
        drag.moved = true
        suppress = true
        el.setPointerCapture?.(event.pointerId)
        el.dataset.dragging = ''
      }
      commit({ ...drag.view, x: drag.view.x + dx, y: drag.view.y + dy })
    }
    const up = (event: PointerEvent) => {
      pointers.delete(event.pointerId)
      if (pointers.size < 2) pinch = null
      if (pointers.size === 0) {
        drag = null
        delete el.dataset.dragging
      } else if (pointers.size === 1) {
        const [rest] = [...pointers.values()]
        drag = { x: rest?.x ?? 0, y: rest?.y ?? 0, view: view(), moved: true }
      }
    }
    const click = (event: MouseEvent) => {
      if (!suppress) return
      suppress = false
      event.preventDefault()
      event.stopPropagation()
    }
    const wheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault()
        const current = view()
        commit(zoomAt(current, current.k * Math.exp(-event.deltaY * WHEEL_ZOOM), local(event)))
      } else if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
        event.preventDefault()
        const current = view()
        commit({ ...current, x: current.x - event.deltaX })
      }
    }
    const dragstart = (event: Event) => event.preventDefault()
    el.addEventListener('pointerdown', down)
    el.addEventListener('pointermove', move)
    el.addEventListener('pointerup', up)
    el.addEventListener('pointercancel', up)
    el.addEventListener('click', click, true)
    el.addEventListener('wheel', wheel, { passive: false })
    el.addEventListener('dragstart', dragstart)
    return () => {
      el.removeEventListener('pointerdown', down)
      el.removeEventListener('pointermove', move)
      el.removeEventListener('pointerup', up)
      el.removeEventListener('pointercancel', up)
      el.removeEventListener('click', click, true)
      el.removeEventListener('wheel', wheel)
      el.removeEventListener('dragstart', dragstart)
    }
  }, [viewport, view, commit])
}
