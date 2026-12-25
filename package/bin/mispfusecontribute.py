import import_declare_test  # noqa: F401
from splunklib.searchcommands import Configuration, GeneratingCommand, Option, dispatch, validators
from mispfuse_lib.workflows import run_contribution


@Configuration(distributed=False)
class MispFuseContributeCommand(GeneratingCommand):
    account = Option(require=True)
    mode = Option(default='preview', validate=validators.Set('preview', 'submit'))
    action = Option(default='create', validate=validators.Set('create', 'append', 'publish', 'sighting'))
    title = Option(default='Intelligence from Splunk')
    ioc_type = Option(default='domain')
    value = Option(default='')
    target = Option(default='')
    distribution = Option(default=0, validate=validators.Integer(minimum=0, maximum=4))
    sharinggroup = Option(default='')
    sightingtype = Option(default=0, validate=validators.Integer(minimum=0, maximum=2))
    confirmation = Option(default='')
    operationid = Option(default='')

    def generate(self):
        return run_contribution(self)


if __name__ == '__main__':
    dispatch(MispFuseContributeCommand)
