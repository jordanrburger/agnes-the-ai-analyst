import { ReadMore } from '../../patterns'

export function BoundInstructions({ instructions, path }: { instructions: string; path: string }) {
  return (
    <section aria-label="Instructions" className="agent-panel-compact__fields">
      <ReadMore lines={4}>
        <span className="agent-panel-about__instructions">{instructions}</span>
      </ReadMore>
      <p className="agent-panel__quiet">
        {`Bound to ${path} in the template repository — edit it there. Ask an admin to unbind it to edit here.`}
      </p>
    </section>
  )
}
