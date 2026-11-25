import { IronCalc, Model, darkThemeVariables, init, type IronCalcHandle } from '@ironcalc/workbook'
import '@ironcalc/workbook/style.css'
import wasmPackage from '@ironcalc/wasm/package.json'
import { useState, type Ref } from 'react'

export type SheetEngineModel = Model

export const ENGINE_VERSION: string = wasmPackage.version

let ready: Promise<unknown> | null = null

export async function startEngine(): Promise<void> {
  ready ??= init().catch((error: unknown) => {
    ready = null
    throw error
  })
  await ready
}

export function modelFromBytes(bytes: Uint8Array): Model {
  return Model.fromBytes(bytes, 'en')
}

export function SheetSurface({
  model,
  canEdit,
  dark,
  handle,
  onEdit,
}: {
  model: Model
  canEdit: boolean
  dark: boolean
  handle: Ref<IronCalcHandle>
  onEdit: () => void
}) {
  const [root, setRoot] = useState<HTMLDivElement | null>(null)
  return (
    <div
      ref={setRoot}
      style={{ position: 'relative', flex: '1 1 auto', minHeight: 0 }}
      onInputCapture={onEdit}
      onKeyDownCapture={onEdit}
      onPasteCapture={onEdit}
      onCutCapture={onEdit}
    >
      {root && (
        <IronCalc
          ref={handle}
          model={model}
          canEdit={canEdit}
          rootContainer={root}
          themeVariables={dark ? darkThemeVariables : undefined}
        />
      )}
    </div>
  )
}
