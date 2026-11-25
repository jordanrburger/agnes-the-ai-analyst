import { describe, expect, it } from 'vitest'
import { knownStepKind, stepKind } from './stepKind'

describe('stepKind', () => {
  it.each([
    ['mcp__agnes__query', '', 'data'],
    ['mcp__agnes__glossary_search', '', 'definitions'],
    ['mcp__agnes__semantic_model_get', '', 'definitions'],
    ['mcp__agnes__knowledge_search', '', 'knowledge'],
    ['mcp__agnes__graph_neighbors', '', 'knowledge'],
    ['mcp__agnes__collections_search', '', 'documents'],
    ['remember', '', 'memory'],
    ['Edit', '', 'files'],
    ['mcp__agnes__artifact_create', '', 'artifacts'],
    ['mcp__agnes__data_app_deploy', '', 'apps'],
    ['mcp__agnes__agnes_data_app_preview', '', 'apps'],
    ['delegate_to_agent', '', 'agents'],
    ['Skill', '', 'skills'],
    ['mcp__agnes__wallet_paid_fetch', '', 'wallet'],
    ['mcp__agnes__knowledge_digest_get', '', 'knowledge'],
    ['mcp__agnes__library_list', '', 'knowledge'],
    ['mcp__agnes__certified_queries_list', '', 'definitions'],
    ['mcp__agnes__design_system_get', '', 'artifacts'],
    ['mcp__agnes__personal_agent_status', '', 'agents'],
    ['mcp__agnes__store_publish_markdown', '', 'skills'],
    ['mcp__agnes__skill_read', '', 'skills'],
    ['mcp__agnes__stack_subscribe', '', 'data'],
    ['mcp__agnes__apify_search_actors', '', 'web'],
    ['mcp__agnes__apply_semantic_model', '', 'definitions'],
    ['mcp__agnes__documentation_search', '', 'knowledge'],
    ['mcp__agnes__my_secret_test', '', 'connection'],
    ['WebFetch', '', 'web'],
    ['TodoWrite', '', 'plan'],
  ])('%s is %s', (tool, command, kind) => {
    expect(stepKind(tool, command)).toBe(kind)
  })

  it('reads an agnes data command as data and any other command as code', () => {
    expect(stepKind('Bash', 'agnes query "SELECT 1"')).toBe('data')
    expect(stepKind('Bash', 'python analyze.py')).toBe('code')
  })

  it('reads a chained command as code even when it starts with agnes query', () => {
    expect(stepKind('Bash', 'agnes query "SELECT 1" && rm -rf out')).toBe('code')
    expect(stepKind('Bash', 'agnes query "SELECT a || b FROM t"')).toBe('data')
  })

  it('knows when it only guessed', () => {
    expect(knownStepKind('whoami')).toBeUndefined()
    expect(knownStepKind('my_secret_test')).toBe('connection')
    expect(knownStepKind('mcp__linear__get_issue')).toBe('connection')
  })

  it('falls back to a connected tool', () => {
    expect(stepKind('mcp__agnes__crm_search_accounts')).toBe('connection')
    expect(stepKind('mcp__linear__get_issue')).toBe('connection')
  })

  it('gives a connected server its own icon even when the tool name matches an Agnes tool', () => {
    expect(stepKind('mcp__other__query')).toBe('connection')
    expect(stepKind('mcp__agnes-wallet__paid_fetch')).toBe('wallet')
  })

  it('reads Kai host tools and native delegation as built in', () => {
    expect(stepKind('mcp__host__query')).toBe('data')
    expect(stepKind('mcp__host__remember')).toBe('memory')
    expect(stepKind('mcp__agnes-delegation__delegate_to_agent')).toBe('agents')
  })
})
