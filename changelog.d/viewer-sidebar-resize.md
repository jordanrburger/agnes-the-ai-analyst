### Fixed
- **Resizing the Contents sidebar in the artifact viewer follows the mouse.**
  Grabbing its edge no longer makes it jump narrower, and dragging now widens
  it up to its maximum. Before, a long line of text in the artifact squeezed
  the sidebar below its set width, and with the Comments panel open on a
  smaller screen the two panels squeezed each other, so dragging right could
  even shrink it. The side panels now keep their set width and only give way
  where the content area would drop below its minimum.
