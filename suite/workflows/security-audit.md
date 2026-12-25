# Android Security Audit Workflow

1. Load `android-security`.
2. Run `python3 -m aea gate security` and `python3 -m aea gate authority`.
3. Audit `AndroidManifest.xml` (exported components, deep links, backup/cleartext flags), network config, WebViews, cryptography, storage, and PII logging.
4. Report verified findings with exact file paths and remediation steps.
