### Fixed
- **The store review no longer blocks a bundle for using Agnes's own tools.**
  The automated review treated a skill or agent template that tells the agent
  to use built-in Agnes tools (for example posting to the person's
  conversation) as an exfiltration or credential risk. The review now lists
  the built-in tools a bundle names, with their purpose from the tools' own
  definitions, outside the submitted content, and judges the bundle's own
  instructions instead of the safety of the platform's tools.
