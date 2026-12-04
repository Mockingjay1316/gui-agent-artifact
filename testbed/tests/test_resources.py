from types import SimpleNamespace

import pytest

from src.controller.resources import ResourceMonitor, measurements


def stats(memory=100, cpu=1_000_000_000, system=16_000_000_000, cache_key='inactive_file'):
    return {'read': '2026-11-18T00:00:00Z',
            'cpu_stats': {'cpu_usage': {'total_usage': cpu}, 'system_cpu_usage': system, 'online_cpus': 16},
            'memory_stats': {'usage': memory, 'stats': {cache_key: 20}}, 'pids_stats': {'current': 5}}


@pytest.mark.parametrize('cache_key', ['inactive_file', 'total_inactive_file'])
def test_cpu_uses_interval_and_one_core_units_and_memory_excludes_inactive_cache(cache_key):
    first = stats(cache_key=cache_key)
    second = stats(cpu=3_000_000_000, system=32_000_000_000, cache_key=cache_key)
    assert measurements(first, None)['cpu_percent'] is None
    values = measurements(second, first['cpu_stats'])
    assert values['cpu_percent'] == 200  # Two CPU seconds in one second on a 16-core host.
    assert values['memory_usage_bytes'] == 100
    assert values['memory_working_set_bytes'] == 80


def test_aggregate_peak_is_sum_of_same_round_not_sum_of_component_peaks():
    monitor = ResourceMonitor('run-test')
    monitor.add('desktop', 'a')
    monitor.add('reddit', 'b')
    current = {'a': stats(memory=1000), 'b': stats(memory=100)}
    api = SimpleNamespace(inspect_container=lambda _: {'State': {'Running': True}},
                          stats=lambda container_id, **_: current[container_id])
    monitor._sample(SimpleNamespace(api=api))
    current.update(a=stats(memory=100), b=stats(memory=1000))
    monitor.set_stage('running')
    monitor._sample(SimpleNamespace(api=api))
    report = monitor.finish()
    assert report['aggregate']['peaks']['memory_usage_bytes']['value'] == 1100
    assert sum(c['peaks']['memory_usage_bytes']['value'] for c in report['containers'].values()) == 2000
    assert report['containers']['reddit']['peaks']['memory_usage_bytes']['stage'] == 'running'


def test_missing_read_marks_partial_and_stopped_container_does_not_erase_peaks():
    monitor = ResourceMonitor('run-test')
    monitor.add('desktop', 'a')
    monitor.add('harness', 'b')
    broken = False
    running = True

    def read(container_id, **_):
        if broken and container_id == 'b':
            raise TimeoutError('stats timed out')
        return stats()

    api = SimpleNamespace(inspect_container=lambda _: {'State': {'Running': running}}, stats=read)
    client = SimpleNamespace(api=api)
    monitor._sample(client)
    broken = True
    monitor._sample(client)
    running = False
    monitor._sample(client)
    report = monitor.finish()
    assert report['status'] == 'partial'
    assert report['aggregate']['samples'] == 1  # Neither failure nor stopped state is measured zero.
    assert report['aggregate']['peaks']['memory_usage_bytes']['value'] == 200
    assert report['errors'][0]['component'] == 'harness'
    assert report['errors'][0]['count'] == 1


def test_cancelled_before_start_has_no_fabricated_zero_peak():
    report = ResourceMonitor('run-test').finish()
    assert report['status'] == 'not_started'
    assert report['started_at'] is None
    assert report['aggregate']['samples'] == 0
    assert all(value is None for value in report['aggregate']['peaks'].values())
