import { ReadMore } from '../../patterns'

export function BoundInstructions({ instructions, path }: { instructions: string; path: string }) {
  return (
    <section aria-label="Instructions" className="agent-panel-field">
      <span className="agent-panel-field__label">Instructions</span>
      <ReadMore lines={6}>
        <p className="agent-panel-field__text" data-tone="body">
          {instructions}
        </p>
      </ReadMore>
      <p className="agent-panel__quiet">
        {`Bound to ${path} in the template repository — edit it there. Ask an admin to unbind it to edit here.`}
      </p>
    </section>
  )
}
