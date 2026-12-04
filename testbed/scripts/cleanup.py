"""Remove only resources bearing an explicit RTC run ID (including orphaned runs)."""
import argparse
import docker

parser = argparse.ArgumentParser()
parser.add_argument('run_id')
args = parser.parse_args()
if not args.run_id.startswith('run-'):
    parser.error('Pass an explicit run ID')
client = docker.from_env()
for container in client.containers.list(all=True, filters={'label': 'rtc.run_id=' + args.run_id}):
    print('Removing container', container.id)
    container.remove(force=True, v=True)
for network in client.networks.list(filters={'label': 'rtc.run_id=' + args.run_id}):
    print('Removing network', network.id)
    network.remove()
client.close()
