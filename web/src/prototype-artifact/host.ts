export interface PrototypeHost {
  start: string
  navigate?: (href: string) => void
}

declare global {
  interface Window {
    agnesPrototype?: PrototypeHost
    agnesPrototypeLeave?: (href: string | URL) => void
    agnesPrototypeReload?: () => void
    agnesPrototypeBody?: () => HTMLElement
    agnesPrototypeScrollTo?: (...args: [ScrollToOptions?] | [number, number]) => void
    agnesPrototypeSuccess?: (text: string, show: () => () => void, undo: boolean) => () => void
  }
}
