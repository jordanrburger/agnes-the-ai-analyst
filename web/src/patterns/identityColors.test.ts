import { describe, expect, it } from 'vitest'
import { agentColorFor, seedHash } from './identityColors'
import looks from './agentAvatarLooks.json'

describe('agentColorFor', () => {
  it('draws the colours the server predicts when it picks a new agent id', () => {
    for (const { seed, hash, colour } of looks) {
      expect({ seed, hash: seedHash(seed), colour: agentColorFor(seed).name }).toEqual({
        seed,
        hash,
        colour,
      })
    }
  })

  it('gives seeds that name built-in object members a colour like any other seed', () => {
    for (const seed of ['constructor', 'toString', '__proto__']) {
      expect(agentColorFor(seed).name).toMatch(/^[a-z]+$/)
    }
  })
})
