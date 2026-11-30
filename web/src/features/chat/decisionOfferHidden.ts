import { z } from 'zod'

export const DECISION_OFFER_HIDDEN_KEY = 'agnes.decision-offer.hidden'
const HIDDEN_MAX = 200

const Hidden = z.array(z.string())

const hiddenKey = (chatId: string, offerId: string) => `${chatId}:${offerId}`

const readHidden = (): string[] => {
  try {
    const parsed = Hidden.safeParse(
      JSON.parse(localStorage.getItem(DECISION_OFFER_HIDDEN_KEY) ?? '[]'),
    )
    return parsed.success ? parsed.data : []
  } catch {
    return []
  }
}

export const isDecisionOfferHidden = (chatId: string, offerId: string) =>
  readHidden().includes(hiddenKey(chatId, offerId))

export const rememberDecisionOfferHidden = (chatId: string, offerId: string) => {
  const key = hiddenKey(chatId, offerId)
  try {
    const next = [...readHidden().filter((entry) => entry !== key), key].slice(-HIDDEN_MAX)
    localStorage.setItem(DECISION_OFFER_HIDDEN_KEY, JSON.stringify(next))
  } catch {
    return
  }
}
