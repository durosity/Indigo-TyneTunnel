# Release Notes

## v0.2.3 — 2026-12-05

- Added `CFBundleURLTypes` to Info.plist (links the plugin to its GitHub repo; required for Indigo Plugin Store submission)
- No functional changes

## v0.2.2 — 2026-06-06

- Fixed password field to display as masked/hidden in device configuration UI

## v0.2.1 — 2026-06-06

- Fixed spurious `ui_state not defined` error on device startup

## v0.2.0 — 2026-06-06

- Fixed display state column in Indigo device list — balance now shows correctly as `£X.XX`
- Added dedicated `displayState` string state as display target (following Indigo plugin conventions)
- Corrected `UiDisplayStateId` placement in Devices.xml
- Switched to individual `updateStateOnServer` calls for compatibility

## v0.1.0 — 2026-06-06

- Initial release
- TT2 Pre-Paid account balance monitoring via TT2 GraphQL API
- JWT authentication with automatic token refresh
- Configurable polling interval (10 min / 30 min / 1 hour / 6 hours)
- Configurable low balance threshold with `lowBalance` boolean state
- Manual refresh action
- Device states: `balance` (pence), `balancePounds`, `accountLabel`, `accountReference`, `lowBalance`, `lastUpdated`, `status`
