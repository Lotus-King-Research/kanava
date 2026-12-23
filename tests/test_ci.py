from pathlib import Path

import yaml


def test_ci_caps_tests_separately_from_dependency_setup():
    workflow = Path(__file__).resolve().parents[1] / '.github/workflows/ci.yml'
    job = yaml.safe_load(workflow.read_text())['jobs']['test']
    steps = {step.get('if'): step for step in job['steps']}
    test_timeouts = []
    for suite in {entry['suite'] for entry in job['strategy']['matrix']['include']}:
        timeout = steps[f"matrix.suite == '{suite}'"]['timeout-minutes']
        # Glossary scale allows two minutes for the fixture server and five for its test.
        assert timeout > (7 if suite == 'policy-scale' else 0)
        test_timeouts.append(timeout)
    install = next(step for step in job['steps'] if 'playwright install' in step.get('run', ''))
    # The job limit stops a hung step, but leaves the install and the slowest test step their own
    # limits plus five minutes for the other setup, so slow setup never cuts a test short.
    assert job['timeout-minutes'] >= install['timeout-minutes'] + max(test_timeouts) + 5
