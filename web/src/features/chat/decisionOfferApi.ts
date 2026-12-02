import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export type DecisionOfferKind = 'two_answers' | 'rule_vs_definition' | 'not_confirmed'

export type DecisionOfferOutcome =
  | 'settled'
  | 'answered'
  | 'disagreed'
  | 'not_sure'
  | 'asked'
  | 'not_me'
  | 'stopped'
  | 'closed'

export interface DecisionReading {
  label: string
  statement: string
  source: string
}

export interface DecisionOffer {
  offer_id: string
  item_id: string | null
  kind: DecisionOfferKind
  subject: string
  question: string
  readings: DecisionReading[]
  turn_id: string | null
  asked_by: string | null
  note: string | null
  outcome: DecisionOfferOutcome | null
  reading: string | null
  waits_for_review: boolean
  binding: boolean
  settles_by_agreement: boolean
}

export interface DecisionSentTo {
  name: string
  channel: 'chat' | 'conversation'
}

export interface DecisionOfferEnvelope {
  offer: DecisionOffer | null
  sent_to: DecisionSentTo | null
}

export interface DecisionOfferPerson {
  user_id: string
  name: string
  title: string | null
  reason: string
}

export interface DecisionPersonMatch {
  id: string
  email: string
  name: string | null
}

type Reply = Promise<{ data?: unknown; error?: unknown; response: Response }>

interface Init {
  params?: { path?: Record<string, string>; query?: Record<string, string> }
  body?: unknown
}

interface PendingSchemaClient {
  GET: (path: string, init?: Init) => Reply
  POST: (path: string, init?: Init) => Reply
}

const envelope = async (reply: Reply): Promise<DecisionOfferEnvelope> => {
  const data = (await unwrap(reply)) as Partial<DecisionOfferEnvelope> | undefined
  return { offer: data?.offer ?? null, sent_to: data?.sent_to ?? null }
}

export const decisionOfferApi = (api: ApiClient) => {
  const pending = api as unknown as PendingSchemaClient
  const offerPath = (offerId: string) => ({ params: { path: { offer_id: offerId } } })
  return {
    chatDecisionOffer: (chatId: string) =>
      envelope(
        pending.GET('/api/chat/{chat_id}/decision-offer', {
          params: { path: { chat_id: chatId } },
        }),
      ),
    askChatDecisionOffer: (chatId: string, turnId: string) =>
      envelope(
        pending.POST('/api/chat/{chat_id}/decision-offer', {
          params: { path: { chat_id: chatId } },
          body: { turn_id: turnId },
        }),
      ),
    decisionOffer: (offerId: string) =>
      envelope(pending.GET('/api/decision-offers/{offer_id}', offerPath(offerId))),
    openDecisionItem: (itemId: string) =>
      envelope(
        pending.POST('/api/decision-offers/items/{item_id}', {
          params: { path: { item_id: itemId } },
        }),
      ),
    answerDecisionOffer: (offerId: string, reading: string) =>
      envelope(
        pending.POST('/api/decision-offers/{offer_id}/answer', {
          ...offerPath(offerId),
          body: { reading },
        }),
      ),
    notSureDecisionOffer: (offerId: string) =>
      envelope(pending.POST('/api/decision-offers/{offer_id}/not-sure', offerPath(offerId))),
    notMeDecisionOffer: (offerId: string) =>
      envelope(pending.POST('/api/decision-offers/{offer_id}/not-me', offerPath(offerId))),
    decisionOfferPeople: async (offerId: string): Promise<DecisionOfferPerson[]> => {
      const data = (await unwrap(
        pending.GET('/api/decision-offers/{offer_id}/people', offerPath(offerId)),
      )) as { people?: DecisionOfferPerson[] } | undefined
      return data?.people ?? []
    },
    askDecisionOffer: (offerId: string, userId: string, note: string) =>
      envelope(
        pending.POST('/api/decision-offers/{offer_id}/ask', {
          ...offerPath(offerId),
          body: { user_id: userId, ...(note ? { note } : {}) },
        }),
      ),
    stopDecisionOffers: (offerId: string) =>
      envelope(
        pending.POST('/api/decision-offers/stop', {
          params: { query: { offer_id: offerId } },
          body: { enabled: false },
        }),
      ),
    searchDecisionPeople: async (term: string): Promise<DecisionPersonMatch[]> =>
      (
        await unwrap(
          api.GET('/api/directory/people', {
            params: { query: { q: term, view: ['everyone'], limit: 10 } },
          }),
        )
      ).data.flatMap((person) =>
        person.kind === 'person' && person.user_id
          ? [{ id: person.user_id, email: person.email ?? '', name: person.name ?? null }]
          : [],
      ),
  }
}

export type DecisionOfferApi = ReturnType<typeof decisionOfferApi>
