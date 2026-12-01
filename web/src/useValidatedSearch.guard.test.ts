import { ESLint } from 'eslint'
import { resolve } from 'node:path'
import { expect, it } from 'vitest'

it('enforces the validated route-search hook through the web lint configuration', async () => {
  const eslint = new ESLint({ cwd: resolve(import.meta.dirname, '..') })
  const examples = [
    ['src/routes/example.tsx', 'Route.useSearch()', 1],
    ['src/routes/example.tsx', "const { useSearch } = Route; Route['useSearch']()", 2],
    [
      'src/features/example.tsx',
      'import { useSearch as readSearch } from "@tanstack/react-router"; readSearch()',
      1,
    ],
    ['src/features/example.tsx', 'useValidatedSearch(Route)', 0],
  ] as const
  for (const [filePath, source, expected] of examples) {
    const [result] = await eslint.lintText(source, { filePath })
    expect(
      result?.messages.filter((message) => message.ruleId === 'agnes/no-raw-route-search'),
    ).toHaveLength(expected)
  }
})
