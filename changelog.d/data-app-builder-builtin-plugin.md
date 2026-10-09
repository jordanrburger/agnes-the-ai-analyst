### Fixed
- Building a hosted data app from chat works on the embedded-engine provider and on an instance with an Initial Workspace Template override. The data-app skills and the starter scaffold used to live only in the bundled workspace template, so an override tree dropped them and the agent had nothing to start from, while the skill menu still advertised them.

### Changed
- The data-app authoring kit is now a built-in plugin, `data-app-builder`, granted to Everyone and listed only while hosted data apps are on. It carries the `agnes-data-apps-extras` skill, the `nodejs-dashboard` scaffold inside that skill's directory, and the general `dataapp-development` skill vendored from the MIT-licensed `keboola/ai-kit`. Registering the `ai-kit` marketplace by hand is no longer needed; an existing registration keeps working, and where both deliver a skill of the same name the built-in copy wins in both sandbox shapes.
- The `data_app_create` tool description and the extras skill point at the scaffold relative to the skill directory instead of a container-only absolute path.
