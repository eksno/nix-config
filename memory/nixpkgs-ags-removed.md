---
type: project
title: nixpkgs after 2026-09-22 removes ags/astal — update.sh breaks
created: 2026-10-30
---

`./update.sh` runs `nix flake update`. nixpkgs 31ecbac (2026-10-27) throws
`'ags' and 'astal' ecosystem is no longer packaged in nixpkgs, use upstream
flake instead.` The error comes from `system/lib/dotfiles.nix` (the ags block,
`${resolve "ags"}` + the generated package.json that points at astal-gjs).

Last known-good nixpkgs for verse: `6774f7bc253789b113a4f39285dc0fa100abeacc`
(2026-09-22). alpha pins it since commit `a4cc8b3`. Before that, verse ran this
revision from a lock that was never committed, while alpha was still on 2c423e0
(2026-08-22).

Resolved on 2026-11-24: the keyboard overlay uses Eww. The unused AGS package
and Astal dotfile activation were removed. They no longer block newer nixpkgs.
Use `./apply.sh` to apply the current lockfile, or `./update.sh` to update dependencies first.
