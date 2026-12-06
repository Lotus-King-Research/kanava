from pathlib import Path

import yaml


def test_ci_caps_tests_separately_from_dependency_setup():
    workflow = Path(__file__).resolve().parents[1] / '.github/workflows/ci.yml'
    job = yaml.safe_load(workflow.read_text())['jobs']['test']
    assert 'timeout-minutes' not in job
    steps = {step.get('if'): step for step in job['steps']}
    for suite in {entry['suite'] for entry in job['strategy']['matrix']['include']}:
        timeout = steps[f"matrix.suite == '{suite}'"]['timeout-minutes']
        # Glossary scale allows two minutes for the fixture server and five for its test.
        assert timeout > (7 if suite == 'policy-scale' else 0)
