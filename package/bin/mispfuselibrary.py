import import_declare_test  # noqa: F401
from splunklib.searchcommands import Configuration, GeneratingCommand, Option, dispatch
from mispfuse_lib.workflows import run_collection


@Configuration(distributed=False)
class MispFuseLibraryCommand(GeneratingCommand):
    account = Option(require=True)

    def generate(self):
        return run_collection(self, read_only=True)


if __name__ == '__main__':
    dispatch(MispFuseLibraryCommand)
