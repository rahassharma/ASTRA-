# Credential vault primitive (experimental, disconnected)

The primitive is now used by an authenticated Core and Firebase-device sync endpoint; it is **not a complete or production-ready provisioning service**. It
stores device Wi-Fi credentials using AES-256-GCM with a fresh random nonce and
authenticated device ID and revision. Within a caller-owned serialized write
transaction, updates reject stale and conflicting revisions, allow identical
retries, and check that an existing record decrypts before replacement. A worker
can decrypt a record if explicitly given the key and database access.

The system does not yet provide BLE authentication, a credential viewer,
key generation UI, token recovery, key rotation,
backup, revocation, deletion workflow, worker transport or durable storage.
Caller authentication and authorization are mandatory. The caller must execute
`BEGIN IMMEDIATE` (or equivalent serializable locking) before `put`; transaction
commit and durable persistence are its responsibility. Do not use this as an
active service with Render's ephemeral SQLite. A securely managed, independently
backed-up key is required; losing or rotating the key without migration makes
records unreadable. Plaintext still exists in RAM, in the provisioning client,
in the build worker and inside current per-device firmware images.

Device revision generation, torn writes, reset and replay protection across
firmware migration need a real protocol and hardware tests; an arbitrary client
must not be allowed to invent a larger revision. An opt-in firmware build can send its initial header credentials as revision 1, but
does not yet support Wi-Fi changes through BLE. It has not been hardware-tested.
Do not deploy until that protocol and the durable,
transaction-safe database are designed and verified. Test locally with
`python tools/uno-credentials/test_vault.py`.
