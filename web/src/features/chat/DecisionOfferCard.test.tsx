import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  DECISION_OFFER_COPY,
  DecisionOfferCard,
  type DecisionOfferClient,
} from './DecisionOfferCard'
import type { DecisionOffer } from './decisionOfferApi'

const offer: DecisionOffer = {
  offer_id: 'off_1',
  item_id: 'oi_1',
  kind: 'two_answers',
  subject: 'ARR',
  question: 'Which definition of ARR is right?',
  readings: [
    { label: 'A', statement: 'ARR counts signed contracts.', source: 'Finance glossary' },
    { label: 'B', statement: 'ARR counts invoiced revenue.', source: 'Sales handbook' },
  ],
  turn_id: 't1',
  asked_by: null,
  note: null,
  outcome: null,
  reading: null,
  waits_for_review: false,
  binding: true,
  settles_by_agreement: false,
}

const makeClient = (overrides: Partial<DecisionOfferClient> = {}): DecisionOfferClient => ({
  answerDecisionOffer: vi.fn(),
  notSureDecisionOffer: vi.fn(),
  notMeDecisionOffer: vi.fn(),
  decisionOfferPeople: vi.fn().mockResolvedValue([]),
  askDecisionOffer: vi.fn(),
  stopDecisionOffers: vi.fn(),
  searchDecisionPeople: vi.fn().mockResolvedValue([]),
  ...overrides,
})

const renderCard = async (client: DecisionOfferClient) => {
  const rootRoute = createRootRoute({
    component: () => (
      <DecisionOfferCard offer={offer} seed="agnes" client={client} onHide={onHide} />
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  await screen.findByText(offer.question)
  fireEvent.click(screen.getByRole('button', { name: DECISION_OFFER_COPY.answer }))
}

const onHide = vi.fn()

describe('DecisionOfferCard', () => {
  it('answers with a reading and says it is now the company answer', async () => {
    const client = makeClient({
      answerDecisionOffer: vi.fn().mockResolvedValue({
        offer: { ...offer, outcome: 'settled', reading: 'A' },
        sent_to: null,
      }),
    })
    await renderCard(client)
    expect(screen.getByText('Two answers')).toBeInTheDocument()
    expect(screen.getByText('Finance glossary')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'A is right' }))
    expect(await screen.findByRole('status')).toHaveTextContent(DECISION_OFFER_COPY.settled)
    expect(client.answerDecisionOffer).toHaveBeenCalledWith('off_1', 'A')
  })

  it('sends an answer without decision rights to the people who decide', async () => {
    const client = makeClient({
      answerDecisionOffer: vi.fn().mockResolvedValue({
        offer: { ...offer, binding: false, outcome: 'answered', reading: 'B' },
        sent_to: null,
      }),
    })
    const rootRoute = createRootRoute({
      component: () => (
        <DecisionOfferCard
          offer={{ ...offer, binding: false }}
          seed="agnes"
          client={client}
          onHide={onHide}
        />
      ),
    })
    const router = createRouter({
      routeTree: rootRoute,
      history: createMemoryHistory({ initialEntries: ['/'] }),
    })
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: DECISION_OFFER_COPY.answer }))
    expect(await screen.findByText(DECISION_OFFER_COPY.goesToDeciders)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'B is right' }))
    expect(await screen.findByRole('status')).toHaveTextContent(DECISION_OFFER_COPY.answered)
  })

  it('asks a suggested person and says where it was sent', async () => {
    const client = makeClient({
      decisionOfferPeople: vi
        .fn()
        .mockResolvedValue([
          { user_id: 'u2', name: 'Dana Novak', title: 'CFO', reason: 'Owns the ARR metric' },
        ]),
      askDecisionOffer: vi.fn().mockResolvedValue({
        offer: { ...offer, outcome: 'asked' },
        sent_to: { name: 'Dana Novak', channel: 'chat' },
      }),
    })
    await renderCard(client)
    fireEvent.click(screen.getByRole('button', { name: 'Ask someone' }))
    expect(await screen.findByText('CFO · Owns the ARR metric')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Note for them (optional)'), {
      target: { value: 'Finance and sales disagree' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Ask Dana Novak' }))
    expect(await screen.findByRole('status')).toHaveTextContent(
      DECISION_OFFER_COPY.sent({ name: 'Dana Novak', channel: 'chat' }),
    )
    expect(client.askDecisionOffer).toHaveBeenCalledWith(
      'off_1',
      'u2',
      'Finance and sales disagree',
    )
  })

  it('says someone settled it already on a conflict and shows other failures inline', async () => {
    const answerDecisionOffer = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('500', 500))
      .mockRejectedValueOnce(new ApiError('409', 409, [], { error: 'offer_settled' }))
    await renderCard(makeClient({ answerDecisionOffer }))
    fireEvent.click(screen.getByRole('button', { name: 'B is right' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(DECISION_OFFER_COPY.failed)
    fireEvent.click(screen.getByRole('button', { name: 'B is right' }))
    expect(await screen.findByRole('status')).toHaveTextContent(DECISION_OFFER_COPY.gone)
  })
})
