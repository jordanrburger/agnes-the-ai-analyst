import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { AgentIndexRow } from '../agents-list/model'
import { conversationApi } from './api'
import { listConversations } from './FilesTab'

vi.mock('./api', () => ({ conversationApi: { list: vi.fn() } }))

const agent = (is_default: boolean) => ({ id: 'a1', is_default }) as unknown as AgentIndexRow
const list = vi.mocked(conversationApi.list)

describe('listConversations', () => {
  beforeEach(() => {
    list.mockReset()
  })

  it('reads no conversation for Agnes before her first one, without an error', async () => {
    list.mockImplementation(() =>
      Promise.reject(new ApiError('400', 400, [], { error: 'default_agent_has_chats' })),
    )
    expect(await listConversations(agent(true))).toEqual({ live_session_id: null, items: [] })
  })

  it('returns the live conversation when the agent has one', async () => {
    list.mockResolvedValue({ live_session_id: 's1', items: [] })
    expect((await listConversations(agent(true))).live_session_id).toBe('s1')
  })

  it('still fails for a named agent whose listing fails', async () => {
    list.mockImplementation(() => Promise.reject(new ApiError('400', 400, [], null)))
    await expect(listConversations(agent(false))).rejects.toBeInstanceOf(ApiError)
  })
})
