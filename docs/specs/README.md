# specs

One spec per feature, plus specs for fixes and tooling changes. Nothing is
built until its spec is approved by the CTO.

- Start a spec as a copy of `TEMPLATE.md`, named `SPEC-001-short-name.md`.
- Sizes: Mini (sections 1, 5, 6), Standard (1 to 7), Full (1 to 9). Any spec
  touching payments, sign-in, permissions, personal data, database rules or
  uploads must be Full.
- Check a spec: `python3.12 devtool_kit/check_spec.py docs/specs/SPEC-001-short-name.md`
- A spec with no requirement writes `requirements: none` and adds a header
  line `no_requirement_reason: <why>`.
- The approval block is written by the approval command only. Editing an
  approved spec breaks its fingerprint; it must then be approved again.

No specs yet.
