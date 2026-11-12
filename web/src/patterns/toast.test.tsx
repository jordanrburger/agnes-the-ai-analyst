import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { toastShown } from '../test-toasts'
import { flashToast, ToastHost } from './toast'

describe('ToastHost', () => {
  it('shows the toast a page left behind before it navigated here, once', async () => {
    flashToast('Deleted “Pipeline digest”.')
    render(<ToastHost />)
    await toastShown('Deleted “Pipeline digest”.', 'success')
    expect(sessionStorage.getItem('agnes.flash.toast')).toBeNull()
  })

  it('shows a toast written by a classic page in its own shape', async () => {
    sessionStorage.setItem('agnes.flash.toast', JSON.stringify({ kind: 'info', msg: 'Saved.' }))
    render(<ToastHost />)
    await toastShown('Saved.', 'info')
  })
})
