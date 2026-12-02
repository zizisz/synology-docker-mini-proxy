# Contributor agreements

- Keep the gateway read-only and restricted to its fixed upstream hosts.
- Never commit credentials, TLS keys, actual host configuration, or raw deployment records.
- Preserve all upstream license notices and attribution.
- Do not invent a full Docker Hub catalog or fake search pagination.
- Distinguish unit tests, network tests, containers and native Synology verification.
- Run python -m unittest discover -s tests -v after code changes.
