# MISPFuse 2.3.0 — investigation and migration

The existing push command and alert action retain their
2.2.4 interfaces. This version does not import, replace or disable MISP42.

## Set up one read-only account

1. In Configuration, add a dedicated MISP account (for example `soc_read`)
   with a read-only key and TLS verification. Limit it to the appropriate
   organisations and sharing groups in MISP. Use separate accounts for writes.
2. Grant the analyst role the `mispfuse_read` capability. An administrator
   also needs to allow that role for this account in
   `local/mispfuse_access.conf`. Do not modify defaults.

   ```ini
   [soc_read]
   read_roles = soc_analyst
   ```

3. Test under the actual analyst's session. The authenticated read handler
   checks the caller's capability and account role on every page, including
   requests made directly to its REST route. The service uses the server
   token for local connection discovery and the configured credentials;
   the analyst gets search data, never the MISP key. No global password
   listing or server configuration grant is needed. Confirm that another role
   and another account are denied before enabling users. Separate capabilities
   and per-account roles govern the new collect, contribute and publish
   commands; those checks do not replace controls on legacy outbound paths.

## Check IDS intent when migrating

For `mispfuseget`, use `to_ids=false` to select only non-IDS indicators;
omit it to include both. In a side-by-side lab comparison,
MISP42 6.1.0 returned both flags with its native false option. Confirm the
intended filter before migrating a saved search. For outbound pushes, an
explicit true or false overrides every field mapping. Omit the option for
the template's own per-field settings.

## Investigate

Select **Investigate**, enter the account name and use **Submit**. The initial
window is seven days since publication. Clear it with `*` when looking for
unpublished or older events. Select a row for the original MISP context.
Event matches return whole events: do not treat every nested attribute as
detection-ready.

```spl
| mispfuseget account=soc_read resource=attributes last=30d published=true to_ids=true ioc_type="domain,ip-dst" category="Network activity"
```

```spl
| mispfuseget account=soc_read resource=events eventid=123
```

```spl
| makeresults
| eval dest_ip="192.0.2.44"
| mispfuseenrich account=soc_read field=dest_ip ioc_type=ip-dst published=true to_ids=true
| table mispfuse_record_type mispfuse_lookup_status mispfuse_match_count mispfuse_status mispfuse_reason mispfuse_source mispfuse_lookups
```

- Fetch: narrow by `value`, `uuid`, `eventid` (number or UUID), or one or
  more comma-separated MISP types in `ioc_type`. Enrichment uses one type:
  ip-src, ip-dst, domain, hostname, md5, sha1, sha256 or sha512.
- Both: `tags` and `category` accept comma-separated entries. Use
  `published=true|false`, `timestamp` for changes, or `last` or
  `publish_timestamp` for publication. Times accept 30m, 12h, 7d, Unix
  seconds or two comma-separated Unix timestamps in ascending order.
- Attributes: `to_ids=true` requires MISP's enabled warning lists. Explicit
  `warninglist=false` conflicts with it; `warninglist=true` also works on
  context searches. No lists enabled means nothing can be excluded. To tell
  a suppressed page from the end of results, MISPFuse can request that page
  without suppression, discard its contents and continue. Both requests
  count toward limits.
- Every run should end with a separate status record. If it is absent,
  partial or error, do not replace a lookup or infer absence. A completed
  no_match applies only to the chosen account and filters. Check invalid
  values separately. Default maximum: 1,000 records; maximum configurable:
  10,000. Page, time and byte limits may stop the search earlier.

## Migrate by workflow

| Existing use | MISPFuse path | Verify before switching |
|---|---|---|
| mispgetioc, mispgetattribute | mispfuseget resource=attributes | Map type to ioc_type. Compare UUID, event UUID, value, type, tags and IDS eligibility. |
| mispgetevent | mispfuseget resource=events | Compare event UUID and inspect nested attributes in mispfuse_context. |
| mispsearch | mispfuseenrich | Exact matching only. Original rows are in mispfuse_source, per-value results in mispfuse_lookups. |
| mispfetch, misprest, recurring lookup refresh, custom alert actions | Manual review | No drop-in translation. Keep them enabled until a verified replacement exists. |

Use `python tools/misp42_inventory.py savedsearches.conf` on an exported copy.
Review macros, joins, exclusions, field names and scheduled lookup writers
separately. MISPFuse prefixes output with `mispfuse_`: for example,
`mispfuse_uuid`, `mispfuse_event_uuid`, `mispfuse_type`, `mispfuse_value`,
`mispfuse_category`, `mispfuse_tags`, `mispfuse_to_ids` and
`mispfuse_published`. Do not count the status row as an indicator.

Use a separate standalone installation for clean-install tests. Do not start
Splunk against a populated KV Store with its collection definitions missing.
Keep backups outside the apps directory so a second copy cannot register
competing REST handlers. Verify both KV data and configuration at rollback.
Before upgrade, back up the app including local settings and metadata, saved
searches, and KV collections. Keep the prior archive and credentials protected.
Compare read-only results side by side, never duplicate live write actions.
For rollback, suspend new schedules, preserve journals, restore the previous
app and its local configuration during maintenance, restart and verify the
old commands. Reconcile any MISP writes separately; restoring Splunk does not
undo them. Automatic incremental sync, retention, ES and cluster support have
not been qualified for these new workflows.
