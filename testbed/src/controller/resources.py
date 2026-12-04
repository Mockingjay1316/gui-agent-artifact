"""Sample this run's Docker containers; retain observed peaks until cleanup."""
import threading
import time

import docker

from src.controller.records import now

METRICS = ('cpu_percent', 'memory_usage_bytes', 'memory_working_set_bytes', 'pids')


def measurements(stats, previous_cpu):
    cpu = stats['cpu_stats']
    percent = None  # A single one-shot sample has no CPU interval yet.
    if previous_cpu is not None:
        used = cpu['cpu_usage']['total_usage'] - previous_cpu['cpu_usage']['total_usage']
        elapsed = cpu['system_cpu_usage'] - previous_cpu['system_cpu_usage']
        if used >= 0 and elapsed > 0:
            percent = round(used / elapsed * cpu['online_cpus'] * 100, 4)
    memory = stats['memory_stats']
    usage = memory['usage']
    # Same inactive-file subtraction as docker stats on Linux cgroup v1/v2.
    cache = memory['stats'].get('total_inactive_file', memory['stats'].get('inactive_file', 0))
    return {'cpu_percent': percent, 'memory_usage_bytes': usage,
            'memory_working_set_bytes': usage - cache if cache < usage else usage,
            'pids': stats['pids_stats']['current']}


def empty_summary():
    return {'samples': 0, 'cpu_samples': 0, 'first_sample_at': None, 'last_sample_at': None,
            'peaks': {metric: None for metric in METRICS}}


def record_sample(summary, values, timestamp, stage):
    summary['samples'] += 1
    summary['cpu_samples'] += values['cpu_percent'] is not None
    summary['first_sample_at'] = summary['first_sample_at'] or timestamp
    summary['last_sample_at'] = timestamp
    for metric, value in values.items():
        peak = summary['peaks'][metric]
        if value is not None and (peak is None or value > peak['value']):
            summary['peaks'][metric] = {'value': value, 'sampled_at': timestamp, 'stage': stage}


class ResourceMonitor:
    def __init__(self, run_id):
        self.run_id = run_id
        self.interval = 1.0
        self.containers = {}
        self.aggregate = empty_summary()
        self.previous_cpu = {}
        self.errors = {}
        self.stage = 'provisioning'
        self.started_at = None
        self.max_sample_span = 0.0
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        self.started_at = now()
        self.thread = threading.Thread(target=self._work, name=f'{self.run_id}-resources', daemon=True)
        self.thread.start()

    def add(self, component, container_id):
        with self.lock:
            self.containers[component] = {'container_id': container_id, **empty_summary()}

    def set_stage(self, stage):
        with self.lock:
            self.stage = stage

    def _error(self, component, error):
        key = (component, type(error).__name__, str(error))
        entry = self.errors.setdefault(key, {'component': component, 'type': key[1], 'message': key[2],
                                            'count': 0, 'first_at': now()})
        entry.update(count=entry['count'] + 1, last_at=now())

    def _sample(self, client):
        started = time.monotonic()
        with self.lock:
            containers, stage = list(self.containers.items()), self.stage
        current, failed = [], False
        for component, summary in containers:
            container_id = summary['container_id']
            try:
                if not client.api.inspect_container(container_id)['State']['Running']:
                    self.previous_cpu.pop(component, None)
                    continue
                stats = client.api.stats(container_id, stream=False, one_shot=True)
                if not stats['memory_stats']:
                    # The process can exit between inspect and stats.
                    if not client.api.inspect_container(container_id)['State']['Running']:
                        self.previous_cpu.pop(component, None)
                        continue
                    raise RuntimeError('Docker returned no memory statistics for a running container')
                values = measurements(stats, self.previous_cpu.get(component))
                self.previous_cpu[component] = stats['cpu_stats']
                record_sample(summary, values, stats['read'], stage)
                current.append(values)
            except Exception as error:
                self._error(component, error)
                self.previous_cpu.pop(component, None)
                failed = True
        # Sum one polling round, never the independent per-container maxima.
        # Do not turn a failed read into a zero or reuse stale measurements.
        if current and not failed:
            total = {key: sum(row[key] for row in current) if all(row[key] is not None for row in current)
                     else None for key in METRICS}
            record_sample(self.aggregate, total, now(), stage)
        self.max_sample_span = max(self.max_sample_span, time.monotonic() - started)

    def _work(self):
        client = None
        try:
            # Separate client: stats sampling never blocks the agent/control loop.
            client = docker.from_env(timeout=3)
            while not self.stop.is_set():
                started = time.monotonic()
                self._sample(client)
                self.stop.wait(max(0, self.interval - (time.monotonic() - started)))
            self._sample(client)  # Last read while containers still exist.
        except Exception as error:
            self._error(None, error)
        finally:
            if client is not None:
                client.close()

    def finish(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join()
        status = ('partial' if self.errors else 'complete' if self.aggregate['samples']
                  else 'no_samples' if self.started_at else 'not_started')
        return {'schema_version': 1, 'run_id': self.run_id, 'status': status,
                'source': 'docker_engine_stats', 'sample_interval_seconds': self.interval,
                'started_at': self.started_at, 'finished_at': now(),
                'scope': {'included': ['reddit', 'desktop', 'harness'],
                          'excluded': ['shared_controller', 'shared_logging', 'docker_daemon', 'remote_model_api']},
                'peak_method': 'maximum_observed_samples', 'cpu_percent_per_core': 100,
                'max_sample_span_seconds': round(self.max_sample_span, 4),
                'aggregate': self.aggregate, 'containers': self.containers,
                'errors': list(self.errors.values())}
