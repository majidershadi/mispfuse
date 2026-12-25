# MISPFuse 2.3.0 release validation

The installable archive is `mispfuse-2.3.0.tar.gz`, build 1798211341
(1,657,486 bytes). SHA-256:
`a626c10c0e235edba1f01f5d10e1704a10a6ca420a7aa6fd9af0e0e34941008f`.

| Validation | Result |
|---|---|
| Unit tests | 133 passed on each of Python 3.7, 3.9 and 3.13 |
| Online AppInspect 4.4.1, cloud | 130 successes, 10 warnings, no errors, failures or future failures |
| Local AppInspect 4.4.1, cloud | 126 successes, 9 warnings, no errors, failures or future failures |
| Local full precert | 129 successes, 10 warnings, no errors, failures or future failures |
| Packaging | SLIM 1.2.8 accepted the app. All three online SLIM checks passed. |

The online report's sorted content hash was reproduced from all 321 packaged
files. The attached JSON is the local cloud-tagged report. Online scanning
also flagged Moment.js 2.30.1 in a browser bundle. The
[advisory](https://github.com/moment/moment/security/advisories/GHSA-4p3w-j4w9-5jqw)
concerns server-side use. Track the upstream UI update, SDK migration and
UCC-generated Mako template warning. AppInspect is not Splunk Cloud approval.

Live checks used standalone Splunk Enterprise 10.4.1 on Linux and MISP
2.5.50. They covered a fresh install, upgrade from 2.2.4 and rollback,
account edits, non-admin permissions, live searches, enrichment, four
outbound templates, direct and scheduled alerts, and a manual snapshot.
Six multipage searches returned all 301 unique test indicators each.
The enrichment check used 1,000 rows with two distinct inputs.

**Upgrade precaution:** Removing local collection definitions during a
clean-install drill left four lab collections empty. All 88 records were
recovered from a verified backup and checked against the pre-test data.
Keep definitions in place, back up KV Store separately, and use another
instance for clean-install testing. See the [upgrade guide](docs/INVESTIGATION_230.md).

Other live Splunk versions, clustered deployments, Windows Splunk and
Splunk Cloud were not tested. Manual collection and contribution are previews.

## Previous release: MISPFuse 2.2.4

Last reviewed: 14 August 2026

This record describes the build and source checks completed for version 2.2.4
on the review date above. These results do not establish compatibility with
every Splunk platform or deployment type.

## Packaging

The runtime requirements are exact-version and hash locked:

- defusedxml 0.7.1
- deprecation 2.1.0
- packaging 23.2
- PySocks 1.7.1
- sortedcontainers 2.4.0
- solnlib 7.0.0
- splunk-sdk 2.1.1
- splunktaucclib 8.2.0
- urllib3 1.26.20

PyMISP and requests are not included. The post-build script checks Python
3.7 syntax, modern 3.9/3.13 and legacy `python3` declarations, the Splunk 8.0.0+ manifest range,
the custom account handler, app identity, dependency lock, and absence of
native binary files.

## Source checks completed

- `globalConfig.json` and `app.manifest` parse successfully.
- All packaged Python files parse with the Python 3.7 grammar.
- The unit suite passes on Python 3.7, Python 3.9.25, and Python 3.13.14.
- The source tree contains no `.so`, `.pyd`, `.dll`, or `.dylib` files.
- Icons are present in the required sizes.
- Runtime requirements use exact versions and hashes.
- UCC 6.5.3 build, packaging, and post-build verification pass.
- AppInspect 4.3.0 reports 0 errors and 0 failures. One future failure remains
  for the UCC-generated Mako Configuration-page template.
- Splunk 10.4.1 `btool` resolves the command, alert action, and REST handlers
  with `python.version = python3` and `python.required = 3.9, 3.13`.
