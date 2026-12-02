export interface PrototypeHost {
  start: string
  navigate?: (href: string) => void
}

declare global {
  interface Window {
    agnesPrototype?: PrototypeHost
  }
}
