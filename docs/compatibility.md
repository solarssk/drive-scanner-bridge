# Compatibility

**In short:** check the scanner protocol, firmware and scan behavior before replacing a working Samba deployment.

## Verified configurations

| Device or service | Version | Evidence |
|---|---|---|
| Canon MAXIFY MB5100 series | Firmware 4.020 | Classic NTLMv2 on TCP 445; physical 2-, 10- and 12-page PDFs reached Drive with matching SHA-256. An independent emulator also verified multipart delivery on the packaged receiver. The final physical scan on published 1.0.0 reached Drive with matching SHA-256. |
| Synology DSM | 7.4.1 | API discovery and physical delivery. |
| Synology Drive Server | 4.0.3 / 4.0.4 | Files API v11; discovery fixture for 4.0.4. |
| Independent SMB client | NT1 | Packaged receiver tests on TCP 445 and 139, classic and extended NTLMv2. |

See the [hardware checklist](roadmap/1.0.0-single-container-smb1.md#what-only-the-real-scanner-can-tell-us).
A software client is not proof that another scanner or firmware works.

## Canon MAXIFY setup

| Setting | Value |
|---|---|
| Share | `printshare` |
| User | `prt01` |
| Protocol | SMB1 / NT1, NTLMv2 |
| `SMB1_MULTIPART_PDF` | `true` |

This scanner closes the PDF between pages and reopens it in a new session.
Finish the job on the scanner and allow 60 seconds after the last close, plus the normal upload delay.

> [!WARNING]
> Keep pauses between pages under 60 seconds. A completed page can have a valid PDF footer and look like the end of the job.
> The receiver checks the header, classic cross-reference offset and EOF marker, not every PDF object.

The mode is only for classic cross-reference table PDFs. The maximum PDF filename is 217 UTF-8 bytes.
A one-byte write probe stays in memory; unfinished PDFs remain in hidden staging files.

## Protocol and limits

| Feature | Behavior |
|---|---|
| TCP ports | 445 and 139, bound to the receiver address |
| Authentication | NTLMv2, classic or extended session setup |
| Unsupported | SMB2/3 negotiation, guest login, NTLMv1, required signing, general-purpose file sharing |
| Active connections | 4, shared across both ports |
| Idle / total connection timeout | 30 seconds / 15 minutes |
| Size | 100,000,000 bytes per scan; 1,000,000,000 logical bytes across the inbox including partials |

These are safety limits, not measured throughput or a guarantee of compatibility with any scanner.
Check [resource limits](architecture.md#the-scanner-side) and [recovery](troubleshooting.md#a-scan-did-not-arrive-in-synology-drive).

## Test another scanner

1. Keep the existing installation and a verified backup.
2. Configure a test folder and a fixed scanner address.
3. Scan one page, a longer document, a reused name and a document with a pause.
4. Verify the complete document in Drive. Compare bytes by SHA-256 where possible.
5. Interrupt a scan and confirm an incomplete file does not reach Drive.

[Report compatibility](https://github.com/solarssk/drive-scanner-bridge/issues/new?template=compatibility.yml) with model, firmware, protocol and results.
Do not post credentials, private scans or network identifiers.

---

[All guides](README.md) · [Back to top](#compatibility)
