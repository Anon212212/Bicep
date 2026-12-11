---
description: Turn a high-level design document into a checked landing zone, a parameter file and a pull request.
---

Use the landing-zone-design skill. The user wants to go from an HLD to a pull request. The HLD is: $ARGUMENTS

1. Read the HLD: `read_hld` for the template layout. If it finds no decisions, use `hld_reading_guide`, read the
   document yourself and call `record_hld_reading`.
2. Show every decision with its quote, the conflicts and the open requirements. Ask which to reject, then
   `apply_hld_reading`.
3. Ask for whatever `check_design` still needs (subscription IDs, SSH key, owner, cost centre). Never make values up.
4. When `next_step` says so, write the parameter file, offer a `plan`, then open the pull request.
5. Finish with `write_document`, and list the open requirements the templates don't build.
