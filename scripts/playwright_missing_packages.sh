#!/usr/bin/env bash
# Prints, one per line, the packages that `npx playwright install --with-deps chromium --only-shell`
# would ask apt for and that are not installed. Fails if Playwright's package list is not found.
# PR CI and the Playwright packages workflow use it (.github/workflows).
set -euo pipefail

packages=$(
  npx playwright install --with-deps --dry-run chromium --only-shell |
    sed -n 's/.* --no-install-recommends \(.*\)"$/\1/p' | tr ' ' '\n' | sort -u
)
[[ -n $packages ]]
mapfile -t list <<< "$packages"
# dpkg-query fails on a package it has never seen; that package is missing too.
installed=$(
  dpkg-query --show --showformat='${db:Status-Abbrev} ${Package}\n' "${list[@]}" 2>/dev/null |
    sed -n 's/^.i  *//p' | sort -u || true
)
comm -23 <(echo "$packages") <(echo "$installed")
