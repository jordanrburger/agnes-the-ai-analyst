import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
  type PanelImperativeHandle,
} from '@keboola/design'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { AsideWidthContext } from './AsideWidth'
import { SplitPaneContext } from './PaneHost'
import { SPLIT_QUERY, useNarrow } from './useNarrow'
import './SplitView.css'

const MIN_HEIGHT = 384
const ASIDE_DEFAULT = 440
const ASIDE_MIN = 320
const ASIDE_WIDE = '65%'
const PANE_MIN = 360

export interface SplitViewProps {
  list: ReactNode
  pane: ReactNode | null
  aside?: ReactNode
  asideOpen?: boolean
  resizableAside?: boolean
  empty?: ReactNode
  /** Sits inside a page, under its header and tabs, rather than filling the
      viewport on its own: it fits the rest of the screen and each side
      scrolls on its own, so the page above never scrolls away. */
  framed?: boolean
  /** Changing it scrolls the pane back to the top: a new record opens at
      its header, not where the last one was left. */
  paneKey?: string
}

function bottomInsets(el: HTMLElement): number {
  let total = 0
  for (
    let node: HTMLElement | null = el;
    node && node !== document.body;
    node = node.parentElement
  ) {
    const style = window.getComputedStyle(node)
    total += parseFloat(style.marginBottom) || 0
    if (node !== el)
      total += (parseFloat(style.paddingBottom) || 0) + (parseFloat(style.borderBottomWidth) || 0)
  }
  return total
}

function useViewportRest(ref: React.RefObject<HTMLElement | null>, framed: boolean): number {
  const [height, setHeight] = useState(0)
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current
      if (!el) return
      const box = el.getBoundingClientRect()
      const top = box.top + window.scrollY
      // A framed view leaves room for the page's own bottom padding, so the
      // page itself never scrolls. Read from the ancestors' styles, never from
      // the document's height: that one moves with this view's own height.
      const below = framed ? bottomInsets(el) : 0
      setHeight(Math.max(MIN_HEIGHT, window.innerHeight - top - below))
    }
    measure()
    // Framed, the page around the view can change height after mount (a
    // header that wraps, a notice that appears): measure again when it does.
    const parent = ref.current?.parentElement
    const observer =
      framed && parent && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null
    if (parent) observer?.observe(parent)
    window.addEventListener('resize', measure)
    return () => {
      observer?.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [ref, framed])
  return height
}

export function SplitView({
  list,
  pane,
  empty,
  aside,
  asideOpen = true,
  resizableAside = false,
  framed = false,
  paneKey,
}: SplitViewProps) {
  const ref = useRef<HTMLDivElement>(null)
  const paneRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    paneRef.current?.scrollTo?.({ top: 0 })
  }, [paneKey])
  const height = useViewportRest(ref, framed)
  const narrow = useNarrow(SPLIT_QUERY)
  const asideRef = useRef<PanelImperativeHandle | null>(null)
  const [wide, setWide] = useState(false)
  const settled = useRef(false)
  const asideShown = resizableAside && !!aside && !!pane && asideOpen
  useEffect(() => {
    if (!asideShown) setWide(false)
  }, [asideShown])
  useEffect(() => {
    if (!settled.current) {
      settled.current = true
      return
    }
    asideRef.current?.resize(wide ? ASIDE_WIDE : ASIDE_DEFAULT)
  }, [wide])
  const collapse = useCallback(() => setWide(false), [])
  const asideWidth = useMemo(
    () => ({ wide, toggle: () => setWide((w) => !w), collapse }),
    [wide, collapse],
  )
  const size = {
    '--split-view-height': height ? `${height}px` : undefined,
  } as CSSProperties
  return (
    <div
      ref={ref}
      className={framed ? 'split-view split-view--framed' : 'split-view'}
      style={size}
      data-aside-open={asideShown ? '' : undefined}
      data-wide={asideShown && wide ? '' : undefined}
    >
      {narrow ? (
        <div className="split-view__column split-view__column--only">{pane ?? list}</div>
      ) : (
        <>
          <div className="split-view__column split-view__column--list" data-pane="list">
            {list}
          </div>
          {resizableAside ? (
            <ResizablePanelGroup orientation="horizontal" className="split-view__group">
              <ResizablePanel id="split-pane" minSize={PANE_MIN}>
                <div ref={paneRef} className="split-view__column split-view__column--pane">
                  <SplitPaneContext.Provider value={true}>
                    {pane ?? empty ?? null}
                  </SplitPaneContext.Provider>
                </div>
              </ResizablePanel>
              {aside && pane && asideOpen ? (
                <>
                  <ResizableHandle />
                  <ResizablePanel
                    id="split-aside"
                    panelRef={asideRef}
                    defaultSize={ASIDE_DEFAULT}
                    minSize={ASIDE_MIN}
                  >
                    <div className="split-view__aside split-view__aside--fluid">
                      <AsideWidthContext.Provider value={asideWidth}>
                        <SplitPaneContext.Provider value={true}>{aside}</SplitPaneContext.Provider>
                      </AsideWidthContext.Provider>
                    </div>
                  </ResizablePanel>
                </>
              ) : null}
            </ResizablePanelGroup>
          ) : (
            <>
              <div ref={paneRef} className="split-view__column split-view__column--pane">
                <SplitPaneContext.Provider value={true}>
                  {pane ?? empty ?? null}
                </SplitPaneContext.Provider>
              </div>
              {aside && pane ? (
                <div
                  className="split-view__column split-view__column--aside"
                  data-open={asideOpen || undefined}
                  aria-hidden={asideOpen ? undefined : true}
                  inert={!asideOpen}
                >
                  <div className="split-view__aside">
                    <SplitPaneContext.Provider value={true}>{aside}</SplitPaneContext.Provider>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </>
      )}
    </div>
  )
}
