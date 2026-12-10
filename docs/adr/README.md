# Architecture decision records

handouts.md is the architecture authority. ADRs record how it is implemented, assumptions that need
owner confirmation, and any proposed deviation (which requires approval; see Agent.md constraint 1).

| ADR | Title | Status |
|---|---|---|
| [0001](0001-module-boundaries.md) | Module boundaries and dependency rules | Accepted |
| [0002](0002-toolchain-and-local-stack.md) | Toolchain, dependency pinning and local stack | Accepted |
| [0003](0003-hosting-and-region.md) | Hosting and data region | Proposed: awaiting owner |
| [0004](0004-configuration-and-mock-providers.md) | Fail-closed configuration and mock-first providers | Accepted |
| [0005](0005-ui-first-studio-on-mock-data.md) | UI-first Studio on a fail-closed mock data source (P10a) | Accepted (owner-directed) |

Template: Context, Decision, Consequences, Open items. Number sequentially; never rewrite an
accepted ADR's decision. Supersede it with a new ADR instead.
