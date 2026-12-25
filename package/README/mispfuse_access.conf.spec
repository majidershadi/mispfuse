[<account_name>]
read_roles = <comma-separated Splunk roles>
collect_roles = <comma-separated Splunk roles>
contribute_roles = <comma-separated Splunk roles>
publish_roles = <comma-separated Splunk roles>
collection = <account-scoped KV collection name starting with mispfuse_>
journal = <separate account-scoped KV collection name starting with mispfuse_>
# Administrators must provision these collections and their role ACLs first.
# Never share a collection or journal between accounts with different readers.
# Missing/empty roles deny access. Policies do not grant credential access.
# The session must additionally have the corresponding mispfuse_* capability.
# Live reads use the authenticated server handler; do not grant global
# password-list privileges. Collection and submission require appropriate
# account, credential and KV Store access for the executing identity.
