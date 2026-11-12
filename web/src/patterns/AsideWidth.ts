import { createContext, useContext } from 'react'

export interface AsideWidth {
  wide: boolean
  toggle: () => void
  collapse: () => void
}

export const AsideWidthContext = createContext<AsideWidth | null>(null)

export function useAsideWidth(): AsideWidth | null {
  return useContext(AsideWidthContext)
}
