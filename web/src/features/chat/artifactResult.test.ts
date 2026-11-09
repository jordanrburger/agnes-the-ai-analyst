import { describe, expect, it } from 'vitest'
import { artifactResultOf } from './artifactResult'
import { publishedVersion } from './artifactStrip'
import { createdAgentOf } from './createdAgentResult'
import type { ToolPart } from './model'

const part = (
  tool: string,
  result: ToolPart['result'],
  state: ToolPart['state'] = 'output-available',
): ToolPart => ({
  type: 'tool',
  tool,
  tool_use_id: 't1',
  state,
  args: { title: 'From args' },
  result,
})

describe('createdAgentOf', () => {
  it('links the canonical agent page and refuses untrusted destinations or failed results', () => {
    const saved = {
      agent_id: 'agent-42',
      name: 'Invoice reviewer',
      conversation_id: 'chat-7',
      slug: 'invoices',
      url: '/chat?session=chat-7',
      created: true,
    }
    const tool = 'mcp__agnes-foundation__create_agent_from_conversation'
    expect(
      createdAgentOf(part(tool, { content: [{ type: 'text', text: JSON.stringify(saved) }] })),
    ).toEqual({
      agentId: 'agent-42',
      name: 'Invoice reviewer',
      conversationId: 'chat-7',
      href: '/agents?open=agent-42',
      undoAvailable: false,
    })
    expect(
      createdAgentOf(part(tool, { ...saved, undo_available: true }))?.undoAvailable,
    ).toBe(true)
    expect(createdAgentOf(part(tool, { ...saved, created: false }))).toMatchObject({
      href: '/agents?open=agent-42',
    })
    expect(
      createdAgentOf(part(tool, { ...saved, url: 'https://evil.test/chat?session=chat-7' })),
    ).toBeNull()
    expect(createdAgentOf(part(tool, saved, 'output-error'))).toBeNull()
    expect(createdAgentOf(part('mcp__untrusted__create_agent_from_conversation', saved))).toBeNull()
  })
})

describe('artifactResultOf', () => {
  it('reads a created artifact out of an MCP envelope', () => {
    const body = JSON.stringify({
      id: 'a1',
      head_version: 1,
      url: 'https://r.example/p/s1',
      title: 'Sales',
    })
    const item = artifactResultOf(
      part('mcp__agnes__artifact_create', { content: [{ type: 'text', text: body }] }),
      'https://r.example',
    )
    expect(item).toMatchObject({
      id: 'a1',
      version: 1,
      created: true,
      title: 'Sales',
      url: 'https://r.example/p/s1',
    })
  })

  it('reads an update by artifact_id and number', () => {
    const item = artifactResultOf(
      part('mcp__agnes__artifact_update', {
        artifact_id: 'a1',
        number: 4,
        url: 'https://r.example/p/s1/',
      }),
      'https://r.example',
    )
    expect(item).toMatchObject({ id: 'a1', version: 4, created: false, title: 'From args' })
  })

  it('reads a result from the foundation tool server too', () => {
    const ok = { id: 'a1', head_version: 1, url: 'https://r.example/p/s1' }
    expect(
      artifactResultOf(part('mcp__agnes-foundation__artifact_create', ok), 'https://r.example'),
    ).toMatchObject({ id: 'a1', version: 1, created: true })
  })

  it('ignores a failed call, another tool and a url off the reader host', () => {
    const ok = { id: 'a1', head_version: 1, url: 'https://r.example/p/s1' }
    expect(artifactResultOf(part('mcp__agnes__artifact_create', ok, 'output-error'), '')).toBeNull()
    expect(artifactResultOf(part('mcp__agnes__query', ok), '')).toBeNull()
    expect(
      artifactResultOf(
        part('mcp__agnes__artifact_create', { ...ok, url: 'http://evil.test/p/s1' }),
        '',
      ),
    ).toBeNull()
  })
})

describe('publishedVersion', () => {
  const target = { ref: 's1', version: 2, title: 'T', url: 'https://r.example/p/s1' }
  const published = {
    artifact_id: 'a1',
    share_id: 's1',
    title: 'T',
    roles: ['new version'],
    new_version: 3,
  }

  it('reports a newer version once, not again for the same one', () => {
    expect(publishedVersion([published], [], target)).toBe(3)
    expect(publishedVersion([published], [published], target)).toBeNull()
  })

  it('ignores a version that is not newer than the docked one', () => {
    expect(publishedVersion([{ ...published, new_version: 2 }], [], target)).toBeNull()
  })
})
