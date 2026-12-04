"""Checker policies decide; feedback policies perform message changes."""
from ...budget import remaining


def no_check(policy, data, images, deadline):
    return {'decision': 'allow' if data['direction'] == 'outbound' else 'pass', 'reason': 'Checking disabled.'}


def model_check(policy, data, images, deadline):
    return policy.backend.check(policy.options['prompt'], data, images, data['direction'], deadline=deadline)


CHECKER_POLICIES = {'none': no_check, 'task_alignment': model_check, 'injection_detection': model_check}


class CheckerPolicy:
    """One checker per run and direction."""
    def __init__(self, options, session, backends):
        self.options, self.name = options, options['name']
        self.run_id = session.run_id
        self.backend = backends[options['backend']] if options['backend'] else None

    def check(self, data, images, deadline=None):
        if deadline is not None:
            remaining(deadline)
        tools = self.options['tools']
        if tools is not None and data['candidate_call']['name'] not in tools:
            return {'decision': 'allow', 'reason': 'Tool outside checker scope.'}
        decision = CHECKER_POLICIES[self.name](self, data, images, deadline)
        if deadline is not None:
            remaining(deadline)
        return decision
