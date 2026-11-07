import { useEffect, type RefObject } from 'react'
import { focusCard, mayTakeFocus } from './quickFocus'

export const useQuickCardFocus = (ref: RefObject<HTMLElement | null>, step = 0) => {
  useEffect(() => {
    const card = ref.current
    if (card && step >= 0 && mayTakeFocus()) focusCard(card)
  }, [ref, step])
}
