import { createContext, useContext } from 'react'

export const StreamSealingContext = createContext(true)

export const useStreamSealing = () => useContext(StreamSealingContext)
