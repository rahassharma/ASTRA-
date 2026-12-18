# ASTRA for macOS

ASTRA for macOS is an Electron desktop shell for the **live** `https://ui.soilsense.kesug.com` service. It starts at `/admin`; use **ASTRA → Open Core** or **Open Admin** to switch. Same-origin site pages and API calls use the website's existing UI, authentication, and endpoints. PDF/other downloads use a native Save dialog. External HTTP(S) links open in the system browser.

## Important scope

- This is **not** an offline copy, a native reimplementation of the endpoints, or a local backend. Internet access and the existing service are required. Features and data are those deployed on the website, which may differ from this Git branch.
- No server secrets are bundled. Login and authorization remain the server's responsibility. macOS keeps this app's web storage separate from Safari/Chrome.
- A Bluetooth device chooser is provided for the site's Web Bluetooth workflow. Bluetooth permissions, actual UNO pairing, push notifications, OAuth redirects, and external integrations require verification on a real Mac and against the live service. OAuth flows that leave the ASTRA domain open in the system browser and may need additional callback support.
- Code signing, notarization, automatic updates and distribution infrastructure are **not** configured. Builds below are unsigned and intended for trusted testing, not public distribution. macOS Gatekeeper may block an unsigned app; use System Settings → Privacy & Security to review it only after verifying its origin. Do not disable Gatekeeper globally.

## Build on a Mac

Install Node.js 22.12+ and Xcode Command Line Tools. From the repository root:

```sh
cd macos-app
npm ci
npm test
npm run dist:mac:arm64  # Apple silicon (M-series)
# or: npm run dist:mac:x64  # Intel
```

The unsigned `.dmg` and `.zip` are created in `macos-app/dist/`. The build downloads Electron and related build tools; it needs internet access. Open the DMG and drag ASTRA to Applications. These builds are not notarized. For production release, configure a Developer ID Application certificate and Apple notarization separately; do not put signing keys or credentials in this repository.

Alternatively, once this workflow exists on the repository’s default branch, run **Build ASTRA macOS app** with this branch selected and download the matching artifact, if Actions billing and macOS runners are available. GitHub does not register a new manually dispatched workflow until it exists on the default branch.

## Development

```sh
cd macos-app
npm ci
npm test
npm start
```

The main window restricts in-app navigation to the exact HTTPS ASTRA origin, uses context isolation and a sandbox with Node integration disabled, and does not bypass TLS validation. The offline message only offers links back to ASTRA. Unit tests exercise URL restrictions, download path sanitization and the mocked main-process behavior; they are not a substitute for testing the packaged app and hardware on macOS.
