# Third-party notices and credits

Predicate's planning examples were built and verified against
the work below. We thank its authors. None of these projects' software is
distributed with Predicate or in the `predicate-lang` package. Where a `.pred`
file reproduces a domain from one of them, its comments cite the original rule
text beside the corresponding Predicate rule, for comparison.

## SHOP: Simple Hierarchical Ordered Planner

- Dana Nau, Yue Cao, Amnon Lotem and Héctor Muñoz-Avila, *SHOP: Simple
  Hierarchical Ordered Planner*, IJCAI 1999.
- SHOP 1.6.2 (May 2002), SourceForge project `shop`, University of Maryland.
  Distributed by its authors under the GNU General Public License.
- Used in: `examples/shop3/`. Its engine descends from an earlier independent
  implementation of SHOP's algorithm. The `order` domain
  (`examples/shop3/domains/order.pred`, `examples/shop3/oracle/cases.lisp`)
  follows SHOP 1.6.2's `order` example domain, with its rule text cited in
  comments.

## SHOP3

- SHOP3, <https://github.com/shop-planner/shop3>. Copyright © 2004–2026
  SIFT, LLC; it builds on SHOP2 from the University of Maryland. Distributed under the Mozilla
  Public License (version 1.1 in its source headers, with GPL-2.0-or-later and
  LGPL-2.1-or-later alternatives).
- Robert P. Goldman and Ugur Kuter, *Hierarchical Task Network Planning in
  Common Lisp: the case of SHOP3*, European Lisp Symposium 2019.
- Used in: `examples/shop3/`. The planner there is an independent implementation
  of SHOP3's core. Domains that follow SHOP3's examples and tests cite their
  source files and rule text in comments. `examples/shop3/oracle/` holds test
  domains written for this port, and transcripts of real SHOP3 4.3.1 runs
  (on SBCL 2.2.9) that the port is checked against. Cases that use SHOP3's own
  example files load them from a separate SHOP3 checkout; those files are not
  in this repository.

## Runtime dependencies

Installed from PyPI, not included in this repository. Each is under its own
license. Hash-pinned versions are in `requirements.txt`.

| Package | License |
|---|---|
| [clipspy](https://github.com/noxdafox/clipspy), which bundles [CLIPS](https://www.clipsrules.net/) | BSD-3-Clause (CLIPS: public domain / MIT-style) |
| [aiohttp](https://github.com/aio-libs/aiohttp) and its dependencies (`linda` extra) | Apache-2.0, MIT, BSD-3-Clause, PSF-2.0 |
| [cffi](https://github.com/python-cffi/cffi), [pycparser](https://github.com/eliben/pycparser), [typing-extensions](https://github.com/python/typing_extensions) | MIT-0, BSD-3-Clause, PSF-2.0 |
