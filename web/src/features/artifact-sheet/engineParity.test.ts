import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { Model, initSync } from '@ironcalc/wasm'
import { describe, expect, it } from 'vitest'
import golden from '../../../../tests/fixtures/sheet_engine_parity_workbook.json'

const WEB = join(__dirname, '..', '..', '..')

function cell(sheet: string, ref: string): [number, number, number] {
  const match = /^([A-Z]+)(\d+)$/.exec(ref)
  const index = golden.sheets.indexOf(sheet)
  if (!match?.[1] || !match[2] || index < 0) throw new Error(`bad cell ${sheet}!${ref}`)
  const column = [...match[1]].reduce((total, letter) => total * 26 + letter.charCodeAt(0) - 64, 0)
  return [index, Number(match[2]), column]
}

describe('the browser engine computes the shared golden workbook', () => {
  it('gives the values the server engine gives for full-column and full-row references', () => {
    const wasm = createRequire(join(WEB, 'package.json')).resolve('@ironcalc/wasm/wasm_bg.wasm')
    initSync({ module: readFileSync(wasm) })
    const model = new Model('parity', 'en', 'UTC', 'en')
    golden.sheets.slice(1).forEach(() => model.newSheet())
    golden.sheets.forEach((name, index) => model.renameSheet(index, name))
    model.pauseEvaluation()
    for (const [sheet = '', ref = '', input = ''] of golden.cells) {
      model.setUserInput(...cell(sheet, ref), input)
    }
    model.evaluate()
    const got = Object.fromEntries(
      Object.keys(golden.expected).map((key) => {
        const [sheet = '', ref = ''] = key.split('!')
        return [key, model.getFormattedCellValue(...cell(sheet, ref))]
      }),
    )
    expect(got).toEqual(golden.expected)
  })
})
