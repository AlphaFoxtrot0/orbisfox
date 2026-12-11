# Releasing OrbisFox

Every installed OrbisFox checks `VERSION` on `main` (raw.githubusercontent.com) every few hours.
A higher number there is offered as an update; installing downloads the `v<VERSION>` tag's source
zip, or `main` if that tag doesn't exist yet. Nothing reaches users until `VERSION` changes.

1. Merge the changes to `main`.
2. If the plugin (`plugin/src`, `plugin/build.gradle`) changed: bump its version in `build.gradle`,
   `manifest.json` and `OrbisFoxBridge.VERSION`. CI rebuilds `plugin/dist/OrbisFoxBridge.jar` and
   commits it to `main` ("Rebuild bundled OrbisFox Bridge jar"). Wait for that commit: the updater
   ships the committed jar.
3. Bump `VERSION` and `orbisfox/__init__.py` together, in a commit titled
   `OrbisFox X.Y.Z: <what changed>`.
4. Tag it `vX.Y.Z` and push the tag. CI publishes the GitHub release with the jar attached
   (tags with a `-`, like `v1.4.0-rc1`, are marked pre-release).

Servers get a new plugin jar only when someone presses *Install plugin* again in the panel.
