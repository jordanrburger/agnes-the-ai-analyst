import { describe, expect, it } from 'vitest'
import { withReturn } from './citation'
import { directiveOf } from './dataApp'
import { claimHref, linkArtifactIds, safeHref } from './sources'

describe('sources', () => {
  it('drops a javascript: url from every href the answer can supply', () => {
    expect(claimHref({ kind: 'document', ref: 'a.pdf', url: 'javascript:alert(1)' })).toBe('')
    expect(claimHref({ kind: 'artifact', ref: 'a', url: 'javascript:alert(1)' })).toBe('')
    expect(safeHref('data:text/html,x')).toBe('')
    expect(safeHref('//evil.example/x')).toBe('')
    expect(withReturn('javascript:alert(1)', 'chat-1')).toBe('')
  })

  it('keeps same-origin paths and http urls, with the way back to the chat', () => {
    expect(claimHref({ kind: 'document', ref: 'a.pdf', url: '/library/x/f/1' })).toBe(
      '/library/x/f/1',
    )
    expect(withReturn('/catalog/t/orders', 'chat-1')).toBe('/catalog/t/orders?from_chat=chat-1')
  })

  it('links an artifact id in inline code but not in a fenced block', () => {
    const claims = [
      { kind: 'artifact', ref: 'abc123', title: 'Q3 report', url: 'https://r.example/p/abc123' },
    ]
    const text = 'See `abc123`.\n```\n`abc123`\n```'
    expect(linkArtifactIds(text, claims)).toBe(
      'See [Q3 report](https://r.example/p/abc123).\n```\n`abc123`\n```',
    )
  })

  it('reads a preview directive out of an MCP envelope', () => {
    const envelope = {
      content: [
        { type: 'text', text: '{"render":"data_app_preview","slug":"s","url":"/apps/s/"}' },
      ],
    }
    expect(directiveOf(envelope)).toEqual({
      render: 'data_app_preview',
      slug: 's',
      url: '/apps/s/',
    })
  })

  it('reads a preview directive out of an MCP envelope sent as a JSON string', () => {
    const envelope = JSON.stringify({
      content: [{ type: 'text', text: '{"render":"data_app_preview_refresh","slug":"s"}' }],
    })
    expect(directiveOf(envelope)).toEqual({ render: 'data_app_preview_refresh', slug: 's' })
  })
})
