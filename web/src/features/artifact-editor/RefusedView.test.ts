import { describe, expect, it, vi } from 'vitest'
import { editChatPath } from './RefusedView'

describe('editChatPath', () => {
  it('does not split an emoji at the title cap', () => {
    vi.stubGlobal('window', { location: { origin: 'https://agnes.test' } })
    const title = `${'a'.repeat(119)}\u{1F600}tail`
    const path = editChatPath('Edit "{title}" at {url}', title, 'art1')
    const prompt = decodeURIComponent(path.slice('/chat?q='.length))
    expect(prompt).toContain('\u{1F600}')
    expect(prompt).not.toContain('tail')
  })
})
