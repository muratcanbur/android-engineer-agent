---
name: android-security
description: Keep Android changes secure and private - exported components and intent validation, secrets and storage, network security, WebView, permissions, logging of personal data, cryptography, dependency risk. Use when a change touches the manifest, networking, storage, authentication, WebViews, deep links or user data, and during review.
---

# Security and privacy

Assume every input from outside the app process is hostile: intents, deep links, content providers,
files on shared storage, clipboard, WebView content, push payloads, server responses.

## Components and IPC

- `android:exported` is explicit on every component. Export only what other apps must reach, and
  protect it with a permission where possible.
- An exported activity/receiver/service/provider validates every extra, action and URI. Never use an
  incoming intent to start another component or to choose a file path, class name or URL without
  allow-listing (intent redirection, path traversal).
- `PendingIntent`: `FLAG_IMMUTABLE`, explicit target component.
- Content providers: `exported=false` unless required; `grantUriPermissions` narrowly; parameterised
  queries only. `FileProvider` paths as narrow as possible.
- Deep links carry attacker-chosen parameters: validate, and do not perform state-changing actions
  from a link without confirmation. Verify App Links for sensitive flows.

## Secrets and storage

- No secrets in source, resources, `BuildConfig`, `gradle.properties` or logs. Anything shipped in the
  APK is public.
- Tokens and sensitive values: Keystore-backed encryption or the project's secure storage wrapper.
  Not plain SharedPreferences/DataStore, not external storage.
- App-private storage by default. Exclude sensitive files from backup (`dataExtractionRules`,
  `fullBackupContent`).
- Clear sensitive data on logout; do not keep it in `SavedStateHandle` or in the saved-state bundle.

## Network

- HTTPS only. Enabling cleartext traffic, trusting user CAs in release, disabling hostname
  verification or accepting all certificates are never acceptable shortcuts; they need approval.
- Never override `onReceivedSslError` to proceed.
- Certificate pinning follows the project's existing approach; changing it is a release decision.
- Do not put secrets or personal data in URLs (they end up in logs).

## WebView

- JavaScript off unless needed. `addJavascriptInterface` only for trusted, first-party content.
- Disable file and content access unless required; never enable universal/file-URL access.
- Load only allow-listed origins; handle navigation in `shouldOverrideUrlLoading`.

## Privacy

- No personal data, tokens, full request/response bodies or precise location in logs, analytics or
  crash reports. Debug logging must be stripped or gated in release.
- Request the narrowest permission, at the time of use, and work without it when denied. A new
  permission needs approval and usually a privacy-policy and store-listing update.
- Screens showing sensitive data: consider `FLAG_SECURE` per the project's policy.
- Clipboard: do not put secrets on it; mark sensitive content as such on recent API levels.

## Crypto and auth

- Use platform or vetted library primitives (AES-GCM, Keystore, BiometricPrompt with a CryptoObject).
  No custom algorithms, no ECB, no static IVs or keys, `SecureRandom` for randomness.
- Biometric success alone is not authentication unless it unlocks a key.

## Dependencies and build

- A new dependency is new attack surface and licence obligation: it needs approval. Prefer what the
  project already ships.
- Do not weaken R8/ProGuard, lint security checks (`ExportedReceiver`, `UnsafeIntentLaunch`,
  `SetJavaScriptEnabled`, `TrustAllX509TrustManager`…) or their baselines.

## Auditing an app

When asked for an audit rather than a change, edit nothing. Read every `AndroidManifest.xml` (exported
components, deep links, backup and cleartext flags), the network security config, WebView setup,
cryptography, storage of tokens and personal data, and logging. Search for committed secrets, also in
the git history. Report each finding with file and line, how it could be exploited and the fix; keep
confirmed findings apart from suspicions. If `aea` is installed, `aea gate security` adds an automated
scan.

## Review questions

What new input does this change accept and where is it validated? What new data leaves the device or
is stored, and is that necessary? What became reachable from outside the app? What would a debug log
or crash report now contain?
