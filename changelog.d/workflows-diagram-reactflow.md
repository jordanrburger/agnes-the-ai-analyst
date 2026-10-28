### Changed
- **The workflow Diagram tab is redrawn as cards.** Each step shows its kind, service and a short description, a decision has a labelled line per outcome, an approval is its own card before its action, parallel and repeated steps sit in titled boxes, and the diagram stacks top to bottom on a phone. Zoom, drag and fit with the buttons, and select a step to jump to its description. Behind the Workflows switch.

### Internal
- **React Flow and elkjs are new web dependencies**, both loaded only on the Diagram tab (React Flow is MIT; elkjs is used under EPL-2.0). New pattern `FlowDiagram` in the pattern catalogue.
