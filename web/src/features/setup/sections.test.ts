import { describe, expect, it } from 'vitest'

import type { SetupInstall } from './api'
import { setupScript } from './sections'

describe('setupScript', () => {
  it('copies the setup script with the server URL filled in, never the raw placeholder', () => {
    const setup = {
      server_url: 'https://agnes.example.com',
      script: 'agnes config set-server "{server_url}" && curl -fsSL {server_url}/cli/install.sh',
    } as SetupInstall

    const script = setupScript(setup)

    expect(script).toBe(
      'agnes config set-server "https://agnes.example.com" && curl -fsSL https://agnes.example.com/cli/install.sh',
    )
  })
})
