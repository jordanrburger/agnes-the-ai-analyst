import { useEffect, useRef, type RefObject } from 'react'
import {
  connectPageOn,
  loadTour,
  onboardingEnabled,
  tourWasDismissed,
  WELCOME_TOUR,
} from './shellBridge'

const COMPOSER_ANCHOR = 'chat-input'

export const useWelcomeTour = ({
  eligible,
  textareaRef,
}: {
  eligible: boolean
  textareaRef: RefObject<HTMLTextAreaElement | null>
}) => {
  const launched = useRef(false)

  useEffect(() => {
    const box = textareaRef.current
    if (box && !box.id) box.id = COMPOSER_ANCHOR
  })

  useEffect(() => {
    if (!eligible || launched.current || !onboardingEnabled() || connectPageOn()) return
    launched.current = true
    void loadTour().then((tour) => {
      if (!tourWasDismissed()) tour?.autoLaunchTour(WELCOME_TOUR)
    })
  }, [eligible])
}
