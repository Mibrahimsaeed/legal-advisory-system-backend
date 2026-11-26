# 3. Other users' resources answer 404, not 403

Date: 2026-11-26 · Status: accepted

## Context
Conversations, documents and generated documents answered 403 when the id
existed but belonged to someone else, and 404 when it did not exist, which
told a caller which ids exist. Three copies of the check also had to be
remembered by every route.

## Decision
`app/common/ownership.get_owned()` fetches by id **and** owner in one query;
"missing" and "not yours" are the same 404. All owner-scoped lookups use it.

## Consequences
Clients cannot distinguish the two cases (intended). The web app treats both
as "not found".
