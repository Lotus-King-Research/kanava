from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / '.github/workflows'


def test_ci_caps_tests_separately_from_dependency_setup():
    job = yaml.safe_load((WORKFLOWS / 'ci.yml').read_text())['jobs']['test']
    steps = {step.get('if'): step for step in job['steps']}
    test_timeouts = []
    for suite in {entry['suite'] for entry in job['strategy']['matrix']['include']}:
        timeout = steps[f"matrix.suite == '{suite}'"]['timeout-minutes']
        # Glossary scale allows two minutes for the fixture server and five for its test.
        assert timeout > (7 if suite == 'policy-scale' else 0)
        test_timeouts.append(timeout)
    restore = next(step for step in job['steps'] if step.get('uses', '').startswith('actions/cache/restore'))
    install = next(step for step in job['steps'] if 'playwright install' in step.get('run', ''))
    # The job limit stops a hung step, but leaves the package restore, the install and the slowest test
    # step their own limits plus five minutes for the other setup, so slow setup never cuts a test short.
    limits = restore['timeout-minutes'] + install['timeout-minutes'] + max(test_timeouts)
    assert job['timeout-minutes'] >= limits + 5


def test_ci_installs_the_playwright_packages_that_their_workflow_caches():
    def steps(workflow, job):
        return yaml.safe_load((WORKFLOWS / workflow).read_text())['jobs'][job]['steps']

    def cache_name(steps):
        return next(step['run'] for step in steps if step.get('id') == 'playwright-packages')

    ci, packages = steps('ci.yml', 'test'), steps('playwright-packages.yml', 'packages')
    # Both name the cache the same way and use the same directory, so PR CI finds what is saved.
    assert cache_name(ci) == cache_name(packages)
    caches = [step for step in ci + packages if step.get('uses', '').startswith('actions/cache/')]
    assert len(caches) == 3
    assert {step['with']['path'] for step in caches} == {'~/playwright-packages'}
    assert {step['with']['key'] for step in caches} == {'${{ steps.playwright-packages.outputs.key }}'}
