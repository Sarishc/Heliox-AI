# Dependency map

Edges are `depends_on` in `STEP-REGISTRY.json`. A step can start only when every dependency is
`done`. Steps not listed here have no dependencies.

```mermaid
graph LR
  HLX-001 --> HLX-002
  HLX-003 --> HLX-036 --> HLX-038
  HLX-003 --> HLX-046
  HLX-046 --> HLX-047
  HLX-046 --> HLX-048
  HLX-046 --> HLX-058
  HLX-009 --> HLX-033 --> HLX-061
  HLX-016 --> HLX-017
  HLX-016 --> HLX-025
  HLX-019 --> HLX-020
  HLX-021 --> HLX-022
  HLX-021 --> HLX-023
  HLX-024 --> HLX-053
  HLX-029 --> HLX-041
  HLX-031 --> HLX-032
  HLX-031 --> HLX-035
  HLX-007 --> HLX-052
  HLX-050 --> HLX-051
  HLX-005 --> HLX-049
  HLX-010 --> HLX-049
  HLX-049 --> HLX-063 --> HLX-064
```

## External blockers (not steps)

| Blocker | Unblocks |
|---|---|
| Owner statement on the production platform and Railway auto-deploy | HLX-003 → HLX-036, HLX-046 → HLX-047/048/058 |
| Owner OK to publish local branches | HLX-004, HLX-037, every `port:` step (owner may prefer a fresh implementation) |
| Cloud sandboxes | HLX-039/040/041 |
| GPU host | HLX-042 |
| Stripe test account | HLX-033 |

## Merge-order hazards

- Ports from `fix/full-product-pass` touch the same files as each other (`teams.py`, `billing.py`,
  `analytics/page.tsx`). Land them one at a time and rebase the next onto the new `main`.
- `security/google-sso-hardening` and draft PR #21 (Auth0) both change `auth_oauth.py`,
  `team_resolution.py` and the login page. Land SSO hardening first.
- HLX-016 (PostgreSQL API tests) will turn some currently green tests red until HLX-009/007/017
  land. Sequence HLX-016 after those, or land it with the known failures marked `xfail` and
  linked to their step IDs.
