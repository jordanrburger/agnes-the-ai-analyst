import { useEffect, type RefObject } from 'react'
import { focusCard, mayTakeFocus } from './quickFocus'

export const useQuickCardFocus = (ref: RefObject<HTMLElement | null>, step = 1) => {
  useEffect(() => {
    const card = ref.current
    if (card && mayTakeFocus()) focusCard(card, step <= 1)
  }, [ref, step])
}
