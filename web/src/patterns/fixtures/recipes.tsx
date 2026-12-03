import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterContextProvider,
} from '@tanstack/react-router'
import createClient from 'openapi-fetch'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { paths } from '../../api/schema'
import type { OpenSocket } from '../../features/chat/stream'
import { parseSearch, stringifySearch } from '../../searchParams'

export function RecipeRouter({ at = '/', children }: { at?: string; children: ReactNode }) {
  const [router] = useState(() =>
    createRouter({
      routeTree: createRootRoute(),
      history: createMemoryHistory({ initialEntries: [at] }),
      parseSearch,
      stringifySearch,
    }),
  )
  return <RouterContextProvider router={router}>{children}</RouterContextProvider>
}

export const RECIPE_CHAT_ID = 'recipe-chat'

const EARLIER_TURNS: [string, string][] = [
  [
    'Which datasets does the sales team use most?',
    'Sales orders and Refunds: together they answer about four in five of the questions the sales team asks.',
  ],
  [
    'Is Refunds up to date?',
    'Yes. It was refreshed this morning at 6:12 and covers every market except Sweden, which loads at noon.',
  ],
  [
    'Who owns Marketing analytics?',
    'John Smith owns it. He also approves who may query its web sessions table.',
  ],
  [
    'What is the difference between a local and a remote dataset?',
    'A local dataset is copied to this instance and queried there. A remote one stays in the warehouse and every question runs on it, so it is always current but each query costs warehouse time.',
  ],
]

const historyRows = () =>
  EARLIER_TURNS.flatMap(([question, answer], i) => [
    { id: `u${i}`, role: 'user', content: question, turn_id: `t${i}` },
    { id: `a${i}`, role: 'assistant', content: answer, turn_id: `t${i}` },
  ])

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

const recipeFetch = async (input: Request) => {
  const path = new URL(input.url).pathname
  if (path.endsWith('/messages')) return json({ messages: historyRows(), next_cursor: null })
  if (path.endsWith('/ticket'))
    return json({ ws_url: `ws://recipe.invalid/${RECIPE_CHAT_ID}`, turn_in_flight: false })
  if (path.endsWith('/status')) return json({ state: 'idle', turns: [] })
  return new Response(null, { status: 404 })
}

export const recipeApi = (): ApiClient =>
  createClient<paths>({ baseUrl: 'http://recipe.invalid', fetch: recipeFetch })

const REPLY =
  'Sales orders, Refunds and Marketing analytics are the three to start with. Open any of them on the left while we talk: this panel stays where it is.'

export const recipeSocket: OpenSocket = (_url, handlers) => {
  let open = true
  queueMicrotask(() => {
    handlers.onOpen()
    handlers.onMessage(JSON.stringify({ type: 'ready', steering_supported: true }))
  })
  const say = (frame: Record<string, unknown>, delay: number) =>
    window.setTimeout(() => open && handlers.onMessage(JSON.stringify(frame)), delay)
  return {
    isOpen: () => open,
    send: (data) => {
      const frame = JSON.parse(data) as { type?: string; client_msg_id?: string }
      if (frame.type !== 'user_msg') return
      const turn = `t-${frame.client_msg_id ?? 'next'}`
      say({ type: 'user_message_ack', client_msg_id: frame.client_msg_id, turn_id: turn }, 50)
      const words = REPLY.split(/(?<= )/)
      words.forEach((word, i) => say({ type: 'token', text: word, turn_id: turn }, 300 + i * 30))
      say({ type: 'done', turn_id: turn }, 400 + words.length * 30)
    },
    close: () => {
      open = false
    },
  }
}
