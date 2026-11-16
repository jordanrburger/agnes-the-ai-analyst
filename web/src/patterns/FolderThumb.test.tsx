import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FolderThumb } from './FolderThumb'

describe('FolderThumb', () => {
  it('draws one sheet per artifact up to three and labels the front', () => {
    const { container } = render(<FolderThumb label="3 artifacts" sheets={3} />)
    expect(container.querySelectorAll('.folder-thumb__sheet')).toHaveLength(3)
    expect(container.textContent).toBe('3 artifacts')
  })

  it('puts the cover on the front sheet and draws no sheets when empty', () => {
    const withCover = render(<FolderThumb label="Empty" sheets={0} cover="/cover.png" />)
    expect(withCover.container.querySelector('.folder-thumb__sheet img')).not.toBeNull()
    const empty = render(<FolderThumb label="Empty" sheets={0} />)
    expect(empty.container.querySelectorAll('.folder-thumb__sheet')).toHaveLength(0)
  })
})
