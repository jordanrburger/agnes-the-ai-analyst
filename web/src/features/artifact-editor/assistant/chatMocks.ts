import { vi } from 'vitest'

export function chatMocks(generation = 0) {
  let current = generation
  return {
    assistChat: vi.fn(async () => ({ generation: current, turns: [] as never[] })),
    clearAssistChat: vi.fn(async () => {
      current += 1
      return { generation: current }
    }),
  }
}
