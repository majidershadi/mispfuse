import import_declare_test  # noqa: F401
from splunklib.searchcommands import Configuration, GeneratingCommand, Option, dispatch, validators
from mispfuse_lib.workflows import run_collection


@Configuration(distributed=False)
class MispFuseCollectCommand(GeneratingCommand):
    account = Option(require=True)
    ttl = Option(default=3600, validate=validators.Integer(minimum=60, maximum=604800))

    def generate(self):
        return run_collection(self)


if __name__ == '__main__':
    dispatch(MispFuseCollectCommand)
