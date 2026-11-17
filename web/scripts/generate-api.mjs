import { writeFile } from 'node:fs/promises'
import { argv } from 'node:process'
import { URL } from 'node:url'
import openapiTS, { astToString } from 'openapi-typescript'

const targets = {
  api: { input: 'openapi.json', output: 'schema.d.ts', options: {} },
  frames: {
    input: 'chat_frames.json',
    output: 'chatFrames.d.ts',
    options: {
      rootTypes: true,
      rootTypesNoSchemaPrefix: true,
      defaultNonNullable: false,
    },
  },
}

const target = targets[argv[2]]
if (!target) throw new Error('Choose api or frames.')
const ast = await openapiTS(
  new URL(`../../tests/snapshots/${target.input}`, import.meta.url),
  target.options,
)
await writeFile(
  new URL(`../src/api/${target.output}`, import.meta.url),
  astToString(ast, { formatOptions: { removeComments: true } }),
)
