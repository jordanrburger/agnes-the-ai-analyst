import { describe, expect, it } from 'vitest'
import { languageFor } from './languageFor'

describe('languageFor', () => {
  it('maps extensions to editor modes', () => {
    expect(languageFor('public/app.js')).toBe('text/javascript')
    expect(languageFor('api/main.py')).toBe('text/x-python')
    expect(languageFor('keboola-config/supervisord.conf')).toBe('text/x-toml')
    expect(languageFor('analysis/model.R')).toBe('text/x-rsrc')
    expect(languageFor('config/app.libsonnet')).toBe('text/jsonnet')
    expect(languageFor('scripts/run.bash')).toBe('text/x-sh')
    expect(languageFor('README.md')).toBe('text/plain')
    expect(languageFor('Makefile')).toBe('text/plain')
  })
})
