import { createContext } from 'react'

export interface IndexLayout {
  docked: boolean
  narrow: boolean
  compact: boolean
  width: number
}

export const IndexLayoutContext = createContext<IndexLayout>({
  docked: false,
  narrow: false,
  compact: false,
  width: 0,
})
