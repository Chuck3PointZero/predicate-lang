# Licensing

Predicate (the `.pred` language implementation, compiler, runtime and the Linda
tuple-space service in this repository) is copyright © 2026 Voicegap Inc.
It is offered under two licenses. You choose one.

## 1. GNU Affero General Public License v3.0 (open source)

The full text is in [`LICENSE`](LICENSE). SPDX identifier: `AGPL-3.0-only`.

You may use, study, modify and redistribute Predicate under the AGPL at no cost.
The condition that matters most in practice is **section 13**: if you modify
Predicate (including the Linda service) and let users interact with it over a
network, you must offer those users the complete corresponding source of your
modified version under the AGPL.

What the AGPL does and does not cover, in plain terms (this is a summary, not
legal advice; the license text governs):

- **Your `.pred` programs.** Programs you write in the `.pred` language are your
  work. Running them with an unmodified Predicate does not by itself place them
  under the AGPL. If you combine Predicate's own code into your program (for
  example by copying runtime or compiler source into it), the AGPL applies to
  that combined work.
- **Generated Python.** The compiler emits Python from your `.pred` source. That
  output imports and calls Predicate's runtime, which is AGPL-licensed. If you
  distribute the generated code together with the runtime, or offer it as a
  network service, treat the combination as covered by the AGPL unless you hold a
  commercial license.
- **Talking to a Linda service over its REST/WebSocket/MCP interface** does not
  make your client a derivative of the service. Modifying and hosting the service
  does trigger section 13.

## 2. Commercial license

If the AGPL's terms do not fit your use, for example you want to embed Predicate
or host a modified Linda service without publishing your changes, a commercial
license is available from Voicegap Inc.

Contact: [hello@voicegap.com](mailto:hello@voicegap.com) with the subject
"Predicate commercial license".

## Contributions

Dual licensing requires that Voicegap Inc. can license every part of the code
under both licenses. For that reason, contributions are accepted only under the
Contributor License Agreement described in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Third-party components

Predicate's planning examples credit and cite SHOP and SHOP3, against which they were
verified; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Those projects remain
under their own licenses, and neither license grant above applies to them.


Predicate depends on third-party packages under their own licenses, listed with
hashes in `requirements.txt`. At the time of the v1.0.0 release, the runtime
closure is under permissive licenses (BSD, MIT, Apache-2.0, PSF-2.0); notably
[clipspy](https://github.com/noxdafox/clipspy) (BSD-3-Clause), which bundles
[CLIPS](https://www.clipsrules.net/). These licenses are compatible with
the AGPL-3.0, and their terms continue to apply to those components.
