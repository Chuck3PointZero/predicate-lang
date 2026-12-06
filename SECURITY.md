# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through GitHub:
[**Report a vulnerability**](https://github.com/Chuck3PointZero/predicate-lang/security/advisories/new)
(the repository's **Security** tab → **Report a vulnerability**).

Please do not open a public issue, pull request or discussion for a suspected vulnerability.

A useful report says which component is affected (the compiler, the runtime, the Linda
server or a client, the judgment worker, an example host), the version or commit, how to
reproduce it, and what an attacker gains.

We will acknowledge the report, keep you informed while we investigate, and coordinate
the fix and its disclosure with you through the advisory. Reporters are credited in the
advisory unless they ask not to be.

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x | Yes |

## Scope

In scope: the `predicate` compiler and runtime, the `linda` server and its clients, the
judgment worker, and the dependency locks and supply-chain tooling.

Out of scope, by design:

- **Untrusted rule programs.** `.pred` programs, including a Linda space's program and the
  functions `eval` runs, execute in the host process with its privileges. Serve and run
  only trusted programs.
- **Resource exhaustion without limits.** The Linda server enforces admission budgets but
  does not bound CPU time or memory per command; production deployments cap them with OS
  limits ([Linda admission budgets](docs/linda-resources.md)).
- **The development server profile.** `python -m linda serve` without
  `--profile production` is an open server meant for local use.
- **Example hosts** that their documentation marks as demos, not deployment boundaries
  ([host capabilities](docs/host-capabilities.md)).

The [OWASP ASVS 5.0.0 Level 2 assessment](docs/security/asvs-5.0.0-l2.md) records what has
and has not been verified.
