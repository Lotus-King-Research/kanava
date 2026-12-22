"""A worker CLI for isolated tests of work that must reach no model; never used by the app worker."""


class NoModelCli:
    def preflight(self, _profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def execute(self, *args, **kwargs):
        raise AssertionError('This work must never reach a model.')
