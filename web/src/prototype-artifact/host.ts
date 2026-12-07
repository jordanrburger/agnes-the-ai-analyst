export interface PrototypeHost {
  start: string
  navigate?: (href: string) => void
  back?: () => void
  refresh?: () => void
  at?: (href: string) => void
}

declare global {
  interface Window {
    agnesPrototype?: PrototypeHost
    agnesPrototypeLeave?: (href: string | URL) => void
    agnesPrototypeReload?: () => void
    agnesPrototypeWord?: (key: string) => string
    agnesPrototypeIsSimulated?: (text: string) => boolean
    agnesPrototypeRealRect?: (element: Element) => DOMRect
    agnesPrototypeBody?: () => HTMLElement
    agnesPrototypeTop?: (element: Element) => number
    agnesPrototypeScrollY?: () => number
    agnesPrototypeScrollTo?: (...args: [ScrollToOptions?] | [number, number]) => void
    agnesPrototypeSuccess?: (
      text: string,
      show: () => () => void,
      undo: (() => void) | null,
    ) => () => void
  }
}
