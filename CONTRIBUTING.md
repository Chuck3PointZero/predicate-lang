# Contributing to Predicate

Thanks for your interest. Bug reports, examples and pull requests are welcome.

## Contributor License Agreement (required)

Predicate is dual-licensed (AGPL-3.0 and commercial; see
[`LICENSING.md`](LICENSING.md)). To keep that possible, every pull request must
include, in its description, this statement from each author of the change:

> I have read and agree to the Predicate Contributor License Agreement in
> CONTRIBUTING.md, for this and all my future contributions to this repository.

### Predicate Contributor License Agreement

By submitting a contribution (code, documentation, examples or other material)
to this repository, you agree that:

1. **You keep your copyright.** You retain ownership of your contribution.
2. **License grant.** You grant Voicegap Inc. and recipients of software it
   distributes a perpetual, worldwide, non-exclusive, no-charge, royalty-free,
   irrevocable license to reproduce, prepare derivative works of, publicly
   display, publicly perform, sublicense and distribute your contribution and
   derivative works, **including under licenses other than the AGPL-3.0, such
   as commercial licenses**.
3. **Patent grant.** You grant Voicegap Inc. and those recipients a perpetual,
   worldwide, non-exclusive, no-charge, royalty-free, irrevocable patent license
   to make, use, sell, offer to sell, import and otherwise transfer your
   contribution, covering patent claims you can license that are necessarily
   infringed by your contribution alone or combined with Predicate.
4. **You have the right to grant this.** The contribution is your original work,
   or you have the right to submit it under these terms. If your employer has
   rights to your work, you have its permission, or it has waived those rights.
5. **No obligation.** Voicegap Inc. is not required to use your contribution,
   and the contribution is provided "as is", without warranty.
6. **Open-source commitment.** Voicegap Inc. will continue to make each
   accepted contribution available under the AGPL-3.0 as part of this project.

Pull requests without the statement above cannot be merged.

## Development

See the README's *Development and CI* section. In short, on Python 3.12 / Linux:

```sh
python3.12 -m venv .venv && . .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pytest tests -q
```

New Python source files start with:

```python
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) Voicegap Inc. and Predicate contributors
```
