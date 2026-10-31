### Fixed
- **An image in Markdown that someone else wrote no longer loads from another
  host.** Chat answers, an agent's greeting, diagrams in an answer, issue text
  and the issue composer, mentions, help hints and comments on a document under
  review show an image from another host as a link to it (or its alt text)
  instead of fetching it, so a shared agent, a co-session peer or a
  prompt-injected answer can no longer make your browser contact a third party
  when you open the page. Images Agnes serves itself still show.
