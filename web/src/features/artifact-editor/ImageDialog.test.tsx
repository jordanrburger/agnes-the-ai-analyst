import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ImageDialog } from './EditorDialogs'

function accepted(media: boolean): string {
  render(<ImageDialog media={media} onAdd={() => {}} onClose={() => {}} />)
  const input = document.querySelector('input[type="file"]')
  return input?.getAttribute('accept') ?? ''
}

describe('ImageDialog', () => {
  it('takes only images when media is not available', () => {
    const accept = accepted(false)
    expect(accept).toContain('image/png')
    expect(accept).not.toContain('video/mp4')
    expect(accept).not.toContain('audio/mpeg')
    expect(screen.getByText('Add an image')).toBeTruthy()
  })

  it('takes the exact video and audio allowlist when media is available', () => {
    const accept = accepted(true)
    for (const type of ['image/webp', 'video/mp4', 'video/webm', 'audio/mpeg', 'audio/ogg']) {
      expect(accept).toContain(type)
    }
    expect(accept).not.toContain('video/*')
    expect(screen.getByText('Add an image, video or audio')).toBeTruthy()
  })
})
