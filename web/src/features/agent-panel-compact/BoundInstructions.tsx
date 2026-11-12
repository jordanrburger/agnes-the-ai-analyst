import { ReadMore } from '../../patterns'
import { PanelField } from './PanelField'

export function BoundInstructions({ instructions, path }: { instructions: string; path: string }) {
  return (
    <section aria-label="Instructions">
      <PanelField label="Instructions">
        <ReadMore lines={6}>
          <p className="agent-panel-field__text" data-tone="body">
            {instructions}
          </p>
        </ReadMore>
        <p className="agent-panel__quiet">
          {`Bound to ${path} in the template repository — edit it there. Ask an admin to unbind it to edit here.`}
        </p>
      </PanelField>
    </section>
  )
}
