import { describe, expect, it } from 'vitest'
import { answerShows } from './answerShows'
import type { ChatMessage, ToolPart } from './model'
import { segmentsOf } from './segments'

const envelope = (payload: object) =>
  JSON.stringify({ content: [{ type: 'text', text: JSON.stringify(payload) }] })

const answer = (parts: ChatMessage['parts']): ChatMessage => ({
  id: 'm1',
  role: 'assistant',
  parts,
})

const shows = (message: ChatMessage, paneErrored: ReadonlySet<string> = new Set()) =>
  answerShows(message, segmentsOf(message.parts), {}, paneErrored)

describe('answerShows', () => {
  it('shows an answer whose only part is a data-app credentials result', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'mcp__host__agnes_data_app_credentials',
      tool_use_id: 't1',
      state: 'output-available',
      args: {},
      result: envelope({ render: 'data_app_credentials', url: 'https://app.example.com' }),
    }
    expect(shows(answer([part]))).toBe(true)
  })

  it('shows an answer whose only part is a remembered note', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'remember',
      tool_use_id: 't2',
      state: 'output-available',
      args: { content: 'Report volumes in hectolitres.', origin: 'stated' },
      result: envelope({ ok: true, id: 'n1', agent_id: 'a1', status: 'pending', replaces: null }),
    }
    expect(shows(answer([part]))).toBe(true)
  })

  it('hides an answer that only holds a pending question', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'AskUserQuestion',
      tool_use_id: 't3',
      state: 'input-available',
      args: {},
    }
    expect(shows(answer([part]))).toBe(false)
  })

  it('hides a data-app tool that has not returned yet', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'agnes_data_app_preview',
      tool_use_id: 't4',
      state: 'input-available',
      args: {},
    }
    expect(shows(answer([part]))).toBe(false)
  })

  it('hides an answer whose only part opened the app preview', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'agnes_data_app_preview',
      tool_use_id: 't5',
      state: 'output-available',
      args: {},
      result: envelope({ render: 'data_app_preview', slug: 'sales', url: '/apps/sales' }),
    }
    expect(shows(answer([part]))).toBe(false)
  })

  it('shows a failed preview unless the pane already shows the error', () => {
    const part: ToolPart = {
      type: 'tool',
      tool: 'agnes_data_app_preview',
      tool_use_id: 't6',
      state: 'output-error',
      args: {},
      result: 'App not found',
    }
    expect(shows(answer([part]))).toBe(true)
    expect(shows(answer([part]), new Set(['t6']))).toBe(false)
  })
})
