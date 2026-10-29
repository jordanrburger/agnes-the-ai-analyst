### Fixed
- Workflows: the readiness check is red, naming the step, its bound and the workflow budget, when an agent step could not start because its default 5 USD bound exceeds `budget.usd`; an agent step may now carry its own `budget.usd` to lower the bound.
- Workflows: the readiness check reports a bad reply-address template once instead of twice, a `default:` written beside `switch:` now says it belongs inside the switch list, and the person-step documentation example is valid YAML.
