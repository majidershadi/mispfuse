"""Read MISP intelligence on the search head only."""
import import_declare_test  # noqa: F401
from splunklib.searchcommands import Configuration, GeneratingCommand, Option, dispatch, validators
from mispfuse_lib.read_commands import execute


@Configuration(distributed=False)
class MispFuseGetCommand(GeneratingCommand):
    account = Option(require=True)
    resource = Option(default='attributes', validate=validators.Set('attributes', 'events'))
    value = Option()
    ioc_type = Option()
    eventid = Option()
    uuid = Option()
    category = Option()
    tags = Option()
    to_ids = Option()
    published = Option()
    warninglist = Option()
    last = Option()
    timestamp = Option()
    publish_timestamp = Option()
    maxrecords = Option(default=1000, validate=validators.Integer(minimum=1, maximum=10000))

    def generate(self):
        return execute(self)


if __name__ == '__main__':
    dispatch(MispFuseGetCommand)
