#!/usr/bin/env bash
# Prints, one per line, the packages that `npx playwright install --with-deps chromium --only-shell`
# would ask apt for and that are not installed. Fails if Playwright's package list is not found.
# PR CI and the Playwright packages workflow use it (.github/workflows).
set -euo pipefail

packages=$(
  npx playwright install --with-deps --dry-run chromium --only-shell |
    sed -n 's/.* --no-install-recommends \(.*\)"$/\1/p'
)
[[ -n $packages ]]
for package in $packages; do
  [[ $(dpkg-query --show --showformat='${db:Status-Abbrev}' "$package" 2>/dev/null) == ii* ]] || echo "$package"
done
