"""Enrich a bounded dataset on the search head (not on indexers)."""
import import_declare_test  # noqa: F401
import json
from splunklib.searchcommands import Configuration, EventingCommand, Option, dispatch, validators
from mispfuse_lib.read_commands import execute


@Configuration()
class MispFuseEnrichCommand(EventingCommand):
    account = Option(require=True)
    field = Option(require=True, validate=validators.Fieldname())
    category = Option()
    tags = Option()
    to_ids = Option()
    published = Option()
    warninglist = Option()
    last = Option()
    timestamp = Option()
    publish_timestamp = Option()
    ioc_type = Option(require=True, validate=validators.Set(
        'ip-src', 'ip-dst', 'domain', 'hostname', 'md5', 'sha1', 'sha256', 'sha512'))
    maxrecords = Option(default=1000, validate=validators.Integer(minimum=1, maximum=10000))

    def transform(self, records):
        if not hasattr(self, '_input_rows'):
            self._input_rows = []
            self._input_bytes = 0
            self._input_stop = None
        for row in records:
            if self._input_stop:
                continue
            size = len(json.dumps(row, ensure_ascii=False).encode('utf-8'))
            if len(self._input_rows) >= int(self.maxrecords) or self._input_bytes + size > 16 * 1024 * 1024:
                self._input_stop = 'input_limit'
                continue
            self._input_rows.append(dict(row))
            self._input_bytes += size
        # SCP v2 invokes transform once per chunk; do not reset budgets/caches.
        if self._finished is False:
            return
        yield from execute(self, self._input_rows)
        self._input_rows = []


if __name__ == '__main__':
    dispatch(MispFuseEnrichCommand, allow_empty_input=True)
