import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { SettingsConfirmationRequired, type SettingItem } from '../../patterns/settingsParts'
import { TransferActions } from './TransferActions'

const ITEMS: SettingItem[] = [
  {
    key: 'instance.name',
    kind: 'text',
    area: 'look',
    group: 'Branding',
    label: 'Company name',
    tier: 'basic',
    value: 'Acme',
    defaultValue: null,
    source: 'changed',
    effect: 'live',
  },
]

describe('TransferActions import', () => {
  it('asks for a confirmation the server requires and saves with it', async () => {
    const onImport = vi
      .fn()
      .mockRejectedValueOnce(
        new SettingsConfirmationRequired('confirm_widen', 'Read with the server?', 'Reads widen.'),
      )
      .mockResolvedValueOnce('Saved 1 change.')
    render(<TransferActions items={ITEMS} instanceName="Acme" onImport={onImport} />)
    await userEvent.click(screen.getByRole('button', { name: 'Import' }))
    await userEvent.type(screen.getByRole('textbox'), 'instance:{enter}  name: "Foundry"')
    await userEvent.click(screen.getByRole('button', { name: 'Check file' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Save 1 change' }))
    expect(await screen.findByText('Read with the server?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm and save' }))
    expect(await screen.findByText('Saved 1 change.')).toBeInTheDocument()
    expect(onImport).toHaveBeenLastCalledWith({ 'instance.name': 'Foundry' }, ['confirm_widen'])
  })
})
