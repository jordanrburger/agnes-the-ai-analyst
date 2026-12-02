export interface PrototypeHost {
  start: string
  navigate?: (href: string) => void
}

declare global {
  interface Window {
    agnesPrototype?: PrototypeHost
    agnesPrototypeLeave?: (href: string | URL) => void
    agnesPrototypeReload?: () => void
  }
}
